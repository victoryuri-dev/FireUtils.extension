# -*- coding: utf-8 -*-
"""
plugin_pacote.py — Fire Utils · lib/
Atualização rápida do plugin por PACOTE: só o código Python (e seus XAML, YAML,
imagens), sem instalador. Mensagem INSTALAR_PACOTE, vinda da dockpane.

Quando serve: mudança em Python, em novos bridges e em arquivos de dados do
plugin. Quando NÃO serve (precisa do instalador): DLLs (webview2_runtime),
startup.py, dependências (pyRevit/WebView2) ou qualquer coisa fora de
`Fire Utils.tab`. O pacote declara a menor versão de instalador que o aceita
(`baseMinima`) e o plugin recusa se a base instalada for menor.

Como é confiável sem certificado do Windows: o pacote é um .zip assinado com uma
chave RSA SUA (installer/scripts/gerar-chave-pacote.ps1). A chave privada fica só
no seu computador; a pública está embutida aqui (_CHAVE_PACOTE_*), como a da
licença — mas é OUTRA chave: a da licença mora nos secrets do Supabase, e esta
não pode ficar em nenhum servidor. Sem assinatura que confira, nada é aplicado.
Conferências, nesta ordem:
  1. Origem: link assinado do bucket certo do projeto certo (plugin_atualizacao).
  2. Assinatura RSA/SHA-256 do .zip inteiro com a chave pública embutida.
  3. O manifesto `pacote.json` DE DENTRO do zip (já assinado) bate com o nome do
     arquivo e com a versão instalada (nunca volta versão; base compatível).
  4. Cada entrada do zip: caminho dentro de `Fire Utils.tab/`, sem `..`, sem
     caminho absoluto, só extensões de código/dados — nunca DLL, EXE nem
     script de instalação.

Aplicação (com o Revit aberto): extrai para uma pasta de preparo, copia os
arquivos por cima da extensão, remove os arquivos de código que saíram do
pacote e grava `VERSION` POR ÚLTIMO — se algo falhar no meio, `VERSION` continua
na versão antiga e a dockpane oferece o pacote de novo (a aplicação é
idempotente). NÃO se guarda a versão anterior: a correção de um pacote ruim é o
pacote seguinte.

Reinício: o Python que a dockpane já carregou fica na memória até o Revit
reiniciar, mas os botões da faixa rodam com código novo a cada clique. Então o
pacote diz QUANTO precisa reiniciar, comparando o que mudou (arquivo a arquivo,
antes de copiar) com o que o painel usa:
  "revit"   mudou um arquivo que a dockpane carregou (ou que ela importa, direta
            ou indiretamente) -> reiniciar o Revit;
  "pyrevit" mudou a estrutura da faixa (bundle.yaml, ícones, script.py de botão,
            botão novo ou removido) -> recarregar o pyRevit;
  "nenhum"  só código usado pelos botões -> já vale no próximo clique.
O pyRevit NÃO é recarregado sozinho: a pessoa precisa salvar o projeto antes,
então a dockpane mostra o botão e manda RECARREGAR_PYREVIT
(tratar_recarregar_pyrevit); se a recarga falhar, ela é avisada para usar o
botão Recarregar da aba pyRevit.
No nível "revit" o reinício do Revit continua necessário.

Mensagens à dockpane: ATUALIZACAO_PROGRESSO / ATUALIZACAO_RESULTADO (as mesmas do
instalador; o resultado traz estado "aplicada").
"""

import io
import json
import os
import re
import shutil
import threading
import time

from family_error_utils import texto_erro
import plugin_atualizacao
import plugin_versao

# Chave PÚBLICA que confere a assinatura dos pacotes (RSA 2048, base64: módulo e
# expoente). Gerada por installer/scripts/gerar-chave-pacote.ps1. Vazio = a
# atualização por pacote está desligada (nada confere).
_CHAVE_PACOTE_MODULO = u"t97/r4Hwg6bvS+XN7k+rpO4KfgOee9xbnHjef7MP1a+pPXqgBXTpRfR5AS5emzRDPvx38BMxotY5yT5BCgY+nmPJSMvIqdCF9Y8SsLWeyYPJJPCCeAbCuSU8DevKFLBOwqP1XxAZI2MrkVsB2jBMVI3P38Wf3QsHh/0pFbyV3+z9UFBxy39vIoZvG7CkXR7nnmRhgTTAH0KNlAYvo345A7VL5AyEZbK4uIhTQl3LbX1e2rRFYX71m3p7/+SdIFxzc8lNbfFmyhkwIP1BSDnqyLCXezjKfDDnozH2/wmeE2PquCLBlsKPRyz0Uf4fuyAupWAr4z17IyzcusqMEWFBJQ=="
_CHAVE_PACOTE_EXPOENTE = u"AQAB"

# O prefixo do pacote no bucket: FireUtils-Pacote-<versão>-base-<instalador>.zip
# (e o .zip.sig ao lado). A base no nome deixa a dockpane decidir sem baixar.
_NOME_PACOTE = re.compile(
    r"^FireUtils-Pacote-(\d+(?:\.\d+){0,3})-base-(\d+(?:\.\d+){0,3})\.zip$")

_PASTA_CODIGO = u"Fire Utils.tab/"
_EXTENSOES = (u".py", u".xaml", u".yaml", u".json", u".png", u".svg", u".ico",
              u".txt", u".md", u".ps1")
# O que o pacote nunca toca (binários e o acervo de famílias).
_PROTEGIDOS = (u"fire utils.tab/lib/webview2_runtime/", u"fire utils.tab/lib/family_library/")

_LIMITE_ZIP = 100 * 1024 * 1024
_LIMITE_DESCOMPACTADO = 300 * 1024 * 1024
# Permite à dockpane recarregar o pyRevit quando a pessoa clica no botão da faixa
# de atualização (RECARREGAR_PYREVIT). Se a chamada falhar, a dockpane avisa e pede
# o recarregamento manual (aba pyRevit > Recarregar). Desligue (False) se o
# recarregamento travar o Revit.
_RECARREGAR_PYREVIT = True

_em_andamento = False
_trava = threading.Lock()


class _Falha(Exception):
    """Falha com texto pronto para o usuário."""


# ---------------------------------------------------------------------------
# Regras puras (testáveis fora do Revit)
# ---------------------------------------------------------------------------

def analisar_nome(nome):
    """(versao, base) de um nome de pacote, ou None."""
    try:
        achou = _NOME_PACOTE.match(nome)
    except TypeError:
        return None
    return (achou.group(1), achou.group(2)) if achou else None


def entrada_permitida(caminho):
    """
    Pode esta entrada do zip ser extraída? Entram o manifesto (`pacote.json`) e
    arquivos de código/dados sob `Fire Utils.tab/`, fora das áreas protegidas.
    `VERSION` NÃO entra: quem o grava é a aplicação, por último.
    """
    if not isinstance(caminho, type(u"")) and not isinstance(caminho, str):
        return False
    if caminho == u"pacote.json":
        return True
    if not caminho.startswith(_PASTA_CODIGO) or caminho.endswith(u"/"):
        return False
    if u"\\" in caminho or u":" in caminho or caminho.startswith(u"/"):
        return False
    partes = caminho.split(u"/")
    if any(p in (u"", u".", u"..") for p in partes):
        return False
    minusculo = caminho.lower()
    if any(minusculo.startswith(p) for p in _PROTEGIDOS):
        return False
    return minusculo.endswith(_EXTENSOES)


def codigo_gerenciado(rel):
    """Um arquivo da extensão que o pacote pode APAGAR por ter saído da versão
    nova (mesmas regras de extensão e áreas protegidas das entradas)."""
    minusculo = rel.lower()
    if not minusculo.startswith(u"fire utils.tab/"):
        return False
    if any(minusculo.startswith(p) for p in _PROTEGIDOS):
        return False
    if u"/__pycache__/" in minusculo:
        return False
    return minusculo.endswith(_EXTENSOES)


def _so_gerado(nomes_e_tipos):
    """True se a pasta só tem o que o próprio Python gera (__pycache__, .pyc/.pyo):
    nenhum arquivo da extensão. `nomes_e_tipos`: [(nome, e_pasta)]."""
    for nome, e_pasta in nomes_e_tipos:
        if e_pasta:
            if nome.lower() != u"__pycache__":
                return False
        elif not nome.lower().endswith((u".pyc", u".pyo")):
            return False
    return True


def _podar_pastas_vazias(raiz):
    """
    Apaga as pastas de `Fire Utils.tab` que ficaram sem nenhum arquivo da
    extensão depois de os órfãos serem removidos (ou só com __pycache__/.pyc).
    Sem isso, uma pasta `.pushbutton` de um botão que saiu da versão continua
    ali, vazia, e o pyRevit a mostra na faixa como um botão em branco, só com o
    nome. As áreas protegidas e a própria `Fire Utils.tab` nunca são tocadas.
    Devolve quantas pastas foram apagadas.
    """
    base = os.path.join(raiz, u"Fire Utils.tab")
    apagadas = 0
    for pasta, _subpastas, _nomes in os.walk(base, topdown=False):
        if os.path.normcase(os.path.abspath(pasta)) == os.path.normcase(os.path.abspath(base)):
            continue
        rel = os.path.relpath(pasta, raiz).replace(u"\\", u"/").lower() + u"/"
        if any(rel.startswith(p) for p in _PROTEGIDOS) or rel == u"fire utils.tab/lib/":
            continue
        try:
            conteudo = [(n, os.path.isdir(os.path.join(pasta, n))) for n in os.listdir(pasta)]
            if _so_gerado(conteudo):
                shutil.rmtree(pasta)
                apagadas += 1
        except (IOError, OSError):
            pass  # em uso: fica; some na próxima aplicação
    return apagadas


_limpeza_de_pastas_feita = False


def limpar_pastas_orfas(postar_mensagem):
    """
    Uma vez por sessão, ao abrir a dockpane: apaga as pastas de botões que
    ficaram vazias de pacotes aplicados antes de `_podar_pastas_vazias` existir
    (o pacote só passou a limpá-las junto com os arquivos órfãos agora). Sem
    isso, o primeiro pacote com a correção não as removeria, pois quem aplica o
    pacote é o código que já estava instalado.

    As pastas saem do disco, mas os botões só somem da faixa quando o pyRevit
    recarrega: se algo foi apagado, a dockpane recebe o mesmo aviso do pacote
    de nível "pyrevit" (botão "Reiniciar pyRevit e aplicar").
    Não faz nada em ambiente de desenvolvimento (sem VERSION).
    """
    global _limpeza_de_pastas_feita
    if _limpeza_de_pastas_feita:
        return
    _limpeza_de_pastas_feita = True
    versao = plugin_versao.versao_instalada()
    if not re.match(r"^\d+(\.\d+){0,3}$", versao or u""):
        return
    try:
        apagadas = _podar_pastas_vazias(plugin_versao.raiz_da_extensao())
    except Exception:
        return
    if apagadas:
        postar_mensagem(u"ATUALIZACAO_RESULTADO", {
            u"ok": True, u"estado": u"aplicada", u"versao": versao,
            u"reinicio": u"pyrevit"})


def validar_manifesto(manifesto, nome, versao_instalada, base_instalada):
    """O manifesto assinado bate com o nome e com o que está instalado?
    Devolve texto de erro ou None."""
    nomeado = analisar_nome(nome)
    if nomeado is None:
        return u"Nome de pacote inválido."
    versao, base = nomeado
    if not isinstance(manifesto, dict) or manifesto.get(u"versao") != versao \
            or manifesto.get(u"baseMinima") != base:
        return u"O manifesto do pacote não bate com o nome do arquivo."
    if not re.match(r"^\d+(\.\d+){0,3}$", versao_instalada or u""):
        return (u"Esta instalação do plugin não tem versão (ambiente de "
                u"desenvolvimento): atualize pelo instalador.")
    if plugin_atualizacao.comparar_versoes(versao, versao_instalada) <= 0:
        return u"A versão instalada ({}) já é a mais recente.".format(versao_instalada)
    if not re.match(r"^\d+(\.\d+){0,3}$", base_instalada or u"") \
            or plugin_atualizacao.comparar_versoes(base, base_instalada) > 0:
        return (u"Este pacote exige o instalador {} ou mais novo (o seu é o {}). "
                u"Baixe o instalador.".format(base, base_instalada))
    return None


def validar_pedido(payload, versao_instalada, base_instalada):
    """Confere o pedido da dockpane (não confiável). (dados, erro)."""
    payload = payload or {}
    nome = payload.get(u"arquivo")
    nomeado = analisar_nome(nome)
    if nomeado is None:
        return None, u"Nome de pacote inválido."
    versao, base = nomeado
    if payload.get(u"versao") != versao:
        return None, u"A versão informada não bate com o pacote."
    if not plugin_atualizacao.url_permitida(payload.get(u"urlPacote"), nome) \
            or not plugin_atualizacao.url_permitida(payload.get(u"urlAssinatura"), nome + u".sig"):
        return None, u"Endereço de download não reconhecido."
    # Checagem antecipada (a definitiva usa o manifesto assinado).
    erro = validar_manifesto({u"versao": versao, u"baseMinima": base}, nome,
                             versao_instalada, base_instalada)
    if erro:
        return None, erro
    return {u"versao": versao, u"base": base, u"nome": nome,
            u"url_pacote": payload[u"urlPacote"], u"url_assinatura": payload[u"urlAssinatura"]}, None


def pacote_ligado():
    return bool(_CHAVE_PACOTE_MODULO and _CHAVE_PACOTE_EXPOENTE)


# ---------------------------------------------------------------------------
# Quanto precisa reiniciar (puro, testável)
# ---------------------------------------------------------------------------

_IMPORT = re.compile(r"^[ \t]*(?:from[ \t]+([\w.]+)[ \t]+import[ \t]+(\([^)]*\)|[\w, \t]+)|import[ \t]+([\w., \t]+))",
                     re.MULTILINE)
_PREFIXO_LIB = u"fire utils.tab/lib/"
# Arquivos de dados que a dockpane lê ao subir (não são .py, então o grafo de
# imports não os enxerga).
_ARQUIVOS_DO_PAINEL = (u"fire utils.tab/lib/family_loader_webview.xaml",)

NIVEIS_REINICIO = (u"nenhum", u"pyrevit", u"revit")


def modulos_importados(fonte):
    """Nomes de módulo citados nos imports de um fonte Python (candidatos: o
    próprio módulo e, em `from X import a, b`, também X.a e X.b)."""
    nomes = set()
    for achou in _IMPORT.finditer(fonte or u""):
        origem, importados, simples = achou.groups()
        if simples:
            for item in simples.split(u","):
                item = item.strip().split(u" as ")[0].strip()
                if item:
                    nomes.add(item)
        else:
            nomes.add(origem)
            for item in re.split(r"[,\s()]+", importados):
                if item and item != u"as":
                    nomes.add(origem + u"." + item)
    return nomes


def _arquivo_do_modulo(nome, arquivos_lib):
    base = _PREFIXO_LIB + nome.replace(u".", u"/")
    for candidato in (base + u".py", base + u"/__init__.py"):
        if candidato in arquivos_lib:
            return candidato
    return None


def alcance_do_painel(iniciais, ler_fonte, arquivos_lib):
    """
    Todos os arquivos de `lib` que a dockpane usa: os que ela já carregou
    (`iniciais`) mais, transitivamente, tudo que eles importam — inclusive os
    imports preguiçosos, ainda não executados nesta sessão, que carregariam o
    código novo misturado com o antigo. Caminhos relativos à raiz da extensão,
    em minúsculas e com "/".
    """
    visto = set()
    fila = [c for c in iniciais if c in arquivos_lib]
    while fila:
        atual = fila.pop()
        if atual in visto:
            continue
        visto.add(atual)
        for nome in modulos_importados(ler_fonte(atual)):
            arquivo = _arquivo_do_modulo(nome, arquivos_lib)
            if arquivo and arquivo not in visto:
                fila.append(arquivo)
            # pacote pai (X/__init__.py) também roda ao importar X.Y
            partes = nome.split(u".")
            for i in range(1, len(partes)):
                pai = _arquivo_do_modulo(u".".join(partes[:i]), arquivos_lib)
                if pai and pai not in visto:
                    fila.append(pai)
    return visto


def classificar_reinicio(mudancas, alcance):
    """
    `mudancas`: {caminho relativo (minúsculo, "/"): "alterado" | "novo" | "removido"}.
    `alcance`: saída de alcance_do_painel. Devolve "nenhum", "pyrevit" ou "revit".
    """
    nivel = u"nenhum"
    for caminho, tipo in mudancas.items():
        if caminho in alcance or caminho in _ARQUIVOS_DO_PAINEL:
            return u"revit"
        if caminho.startswith(u"fire utils.tab/lib/"):
            continue  # só botões usam: código novo a cada clique
        # Faixa: yaml, ícones, script.py e botão novo/removido mudam a estrutura.
        if caminho.startswith(u"fire utils.tab/"):
            nivel = u"pyrevit"
    return nivel


def motivos_do_reinicio(mudancas, alcance, limite=8):
    """Arquivos alterados que fazem o pacote pedir o reinício do Revit (os que a
    dockpane tem carregados). Só para a pessoa/desenvolvedor entender o porquê."""
    achados = sorted(c for c in mudancas if c in alcance or c in _ARQUIVOS_DO_PAINEL)
    return achados[:limite]


# ---------------------------------------------------------------------------
# .NET (só dentro do Revit)
# ---------------------------------------------------------------------------

def _assinatura_confere(caminho_zip, assinatura_b64):
    import clr
    clr.AddReference(u"mscorlib")
    from System import Convert
    from System.IO import File
    from System.Security.Cryptography import RSACryptoServiceProvider

    rsa = RSACryptoServiceProvider()
    try:
        rsa.FromXmlString(
            u"<RSAKeyValue><Modulus>{}</Modulus><Exponent>{}</Exponent></RSAKeyValue>".format(
                _CHAVE_PACOTE_MODULO, _CHAVE_PACOTE_EXPOENTE))
        return bool(rsa.VerifyData(
            File.ReadAllBytes(caminho_zip), u"SHA256",
            Convert.FromBase64String(assinatura_b64.strip())))
    except Exception:
        return False
    finally:
        rsa.Clear()


def _extrair(caminho_zip, preparo):
    """Extrai com as regras de entrada_permitida. Devolve o manifesto e a lista
    de caminhos (relativos à raiz da extensão, com '/')."""
    import clr
    clr.AddReference(u"System.IO.Compression")
    clr.AddReference(u"System.IO.Compression.FileSystem")
    from System.IO.Compression import ZipFile, ZipFileExtensions

    manifesto = None
    arquivos = []
    total = 0
    zip_ = ZipFile.OpenRead(caminho_zip)
    try:
        for entrada in zip_.Entries:
            caminho = entrada.FullName
            if caminho.endswith(u"/") and int(entrada.Length) == 0:
                continue  # pasta vazia
            if not entrada_permitida(caminho):
                raise _Falha(u"O pacote tem um arquivo não permitido ({}); nada foi aplicado.".format(caminho))
            total += int(entrada.Length)
            if total > _LIMITE_DESCOMPACTADO:
                raise _Falha(u"O pacote é maior do que o esperado; nada foi aplicado.")
            destino = os.path.join(preparo, *caminho.split(u"/"))
            pasta = os.path.dirname(destino)
            if not os.path.isdir(pasta):
                os.makedirs(pasta)
            ZipFileExtensions.ExtractToFile(entrada, destino, True)
            if caminho == u"pacote.json":
                with io.open(destino, u"r", encoding=u"utf-8-sig") as arquivo:
                    manifesto = json.loads(arquivo.read())
            else:
                arquivos.append(caminho)
    finally:
        zip_.Dispose()
    if manifesto is None:
        raise _Falha(u"O pacote não tem o manifesto (pacote.json).")
    if not arquivos:
        raise _Falha(u"O pacote está vazio.")
    return manifesto, arquivos


def _copiar_com_tentativas(origem, destino):
    ultimo = None
    for _ in range(5):
        try:
            shutil.copyfile(origem, destino)
            return
        except (IOError, OSError) as ex:
            ultimo = ex
            time.sleep(0.3)
    raise _Falha(u"Não foi possível atualizar {} ({}).".format(os.path.basename(destino), texto_erro(ultimo)))


def _bytes(caminho):
    with io.open(caminho, u"rb") as arquivo:
        return arquivo.read()


def _modulos_carregados(raiz):
    """Arquivos de `lib` que ESTE processo (o da dockpane) já importou, como
    caminhos relativos à raiz, em minúsculas e com "/"."""
    import sys
    lib = os.path.normcase(os.path.abspath(os.path.join(raiz, u"Fire Utils.tab", u"lib")))
    achados = set()
    for modulo in list(sys.modules.values()):
        arquivo = getattr(modulo, u"__file__", None)
        if not arquivo:
            continue
        arquivo = os.path.normcase(os.path.abspath(arquivo))
        if not arquivo.startswith(lib + os.sep):
            continue
        rel = os.path.relpath(os.path.splitext(arquivo)[0] + u".py", os.path.normcase(os.path.abspath(raiz)))
        achados.add(rel.replace(u"\\", u"/").lower())
    return achados


def _arquivos_da_lib(raiz):
    """Todos os .py de `lib`, como caminhos relativos minúsculos com "/"."""
    achados = set()
    base = os.path.join(raiz, u"Fire Utils.tab", u"lib")
    for pasta, _subpastas, nomes in os.walk(base):
        for nome in nomes:
            if nome.lower().endswith(u".py"):
                rel = os.path.relpath(os.path.join(pasta, nome), raiz).replace(u"\\", u"/")
                achados.add(rel.lower())
    return achados


def _aplicar(preparo, arquivos, raiz, versao):
    """Copia por cima, apaga o que saiu e grava VERSION por último. Devolve o
    nível de reinício ("nenhum", "pyrevit" ou "revit"), calculado ANTES de copiar
    (o alcance do painel vem do código antigo, o que está na memória)."""
    novos = set(c.lower() for c in arquivos)

    # O que muda de fato: compara o conteúdo com o que já está instalado.
    mudancas = {}
    for rel in arquivos:
        destino = os.path.join(raiz, *rel.split(u"/"))
        if not os.path.isfile(destino):
            mudancas[rel.lower()] = u"novo"
        elif _bytes(destino) != _bytes(os.path.join(preparo, *rel.split(u"/"))):
            mudancas[rel.lower()] = u"alterado"

    base_codigo = os.path.join(raiz, u"Fire Utils.tab")
    for pasta, _subpastas, nomes in os.walk(base_codigo):
        for nome in nomes:
            rel = os.path.relpath(os.path.join(pasta, nome), raiz).replace(u"\\", u"/")
            if codigo_gerenciado(rel) and rel.lower() not in novos:
                mudancas[rel.lower()] = u"removido"

    arquivos_lib = _arquivos_da_lib(raiz)

    def ler_fonte(rel):
        # `rel` vem em minúsculas; o sistema de arquivos do Windows não diferencia.
        try:
            with io.open(os.path.join(raiz, *rel.split(u"/")), u"r", encoding=u"utf-8-sig") as arquivo:
                return arquivo.read()
        except Exception:
            return u""

    alcance = alcance_do_painel(_modulos_carregados(raiz), ler_fonte, arquivos_lib)
    nivel = classificar_reinicio(mudancas, alcance)
    motivos = motivos_do_reinicio(mudancas, alcance) if nivel == u"revit" else []

    for rel in arquivos:
        destino = os.path.join(raiz, *rel.split(u"/"))
        pasta = os.path.dirname(destino)
        if not os.path.isdir(pasta):
            os.makedirs(pasta)
        if mudancas.get(rel.lower()):
            _copiar_com_tentativas(os.path.join(preparo, *rel.split(u"/")), destino)

    # Órfãos: código que existia e não faz parte desta versão.
    base_codigo = os.path.join(raiz, u"Fire Utils.tab")
    for pasta, _subpastas, nomes in os.walk(base_codigo):
        for nome in nomes:
            completo = os.path.join(pasta, nome)
            rel = os.path.relpath(completo, raiz).replace(u"\\", u"/")
            if codigo_gerenciado(rel) and rel.lower() not in novos:
                try:
                    os.remove(completo)
                except (IOError, OSError):
                    pass  # em uso: fica; some na próxima aplicação

    # Pastas de botões que saíram da versão: sem arquivos, o pyRevit ainda as
    # mostraria como botão em branco. Apagá-las muda a faixa.
    if _podar_pastas_vazias(raiz) and nivel == u"nenhum":
        nivel = u"pyrevit"

    with io.open(os.path.join(raiz, u"VERSION"), u"w", encoding=u"utf-8") as arquivo:
        arquivo.write(versao)
    return nivel, motivos


def _recarregar_pyrevit():
    """Recarrega o pyRevit para o que dá para pegar sem reiniciar (a faixa e os
    scripts dos botões). O Python que a dockpane já carregou só muda quando o
    Revit reinicia, e é isso que a dockpane avisa. Devolve False se falhou."""
    if not _RECARREGAR_PYREVIT:
        return True
    try:
        from pyrevit.loader import sessionmgr
        sessionmgr.load_session()
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# Fluxo
# ---------------------------------------------------------------------------

def tratar_instalar_pacote(uiapp, payload, fila_acoes, postar_mensagem):
    global _em_andamento

    def responder(mensagem):
        fila_acoes.enfileirar(lambda _uiapp: postar_mensagem(u"ATUALIZACAO_RESULTADO", mensagem))

    if not pacote_ligado():
        postar_mensagem(u"ATUALIZACAO_RESULTADO", {
            u"ok": False,
            u"erro": u"Esta versão do plugin não tem a atualização por pacote configurada."})
        return

    versao_instalada = plugin_versao.versao_instalada()
    dados, erro = validar_pedido(payload, versao_instalada, plugin_versao.base_instalada())
    if erro:
        postar_mensagem(u"ATUALIZACAO_RESULTADO", {u"ok": False, u"erro": erro})
        return

    with _trava:
        if _em_andamento:
            postar_mensagem(u"ATUALIZACAO_RESULTADO", {
                u"ok": False, u"erro": u"Já há uma atualização em andamento."})
            return
        _em_andamento = True

    def trabalho():
        global _em_andamento
        try:
            responder(_executar(dados, fila_acoes, postar_mensagem))
        except _Falha as ex:
            responder({u"ok": False, u"erro": u"{}".format(ex)})
        except plugin_atualizacao._Falha as ex:
            responder({u"ok": False, u"erro": u"{}".format(ex)})
        except Exception as ex:
            responder({u"ok": False,
                       u"erro": u"Falha inesperada na atualização: {}".format(texto_erro(ex))})
        finally:
            _em_andamento = False
        # Sem recarregar o pyRevit sozinho: a pessoa precisa salvar o projeto
        # antes, então a dockpane mostra o botão e pede RECARREGAR_PYREVIT
        # (tratar_recarregar_pyrevit) quando ela clicar.

    threading.Thread(target=trabalho).start()


def tratar_recarregar_pyrevit(uiapp, postar_mensagem):
    """
    Recarrega o pyRevit a pedido da dockpane (botão da faixa de atualização,
    depois de a pessoa salvar o projeto). Em caso de sucesso a dockpane é
    recarregada junto e a mensagem não chega; se falhar, avisa para a pessoa
    usar o botão Recarregar da aba pyRevit.
    """
    if not _recarregar_pyrevit():
        postar_mensagem(u"ATUALIZACAO_RESULTADO", {
            u"ok": True, u"estado": u"aplicada", u"reinicio": u"pyrevit",
            u"recarga": u"falhou"})


def _executar(dados, fila_acoes, postar_mensagem):
    def progresso(etapa, percentual=None):
        mensagem = {u"etapa": etapa, u"percentual": percentual}
        fila_acoes.enfileirar(lambda _uiapp: postar_mensagem(u"ATUALIZACAO_PROGRESSO", mensagem))

    pasta = plugin_atualizacao._pasta_atualizacao()
    caminho_zip = os.path.join(pasta, dados[u"nome"])
    preparo = os.path.join(pasta, u"preparo")
    for caminho in (caminho_zip, caminho_zip + u".parcial"):
        if os.path.isfile(caminho):
            os.remove(caminho)
    if os.path.isdir(preparo):
        shutil.rmtree(preparo, True)

    try:
        progresso(u"baixando", 0)
        assinatura = plugin_atualizacao._baixar_texto(dados[u"url_assinatura"])

        ultimo = [-1]

        def ao_progresso(lidos, total):
            if total <= 0:
                return
            pct = int(lidos * 100 // total)
            if pct >= ultimo[0] + 10 or pct == 100:
                ultimo[0] = pct
                progresso(u"baixando", pct)

        plugin_atualizacao._baixar_arquivo(dados[u"url_pacote"], caminho_zip + u".parcial", ao_progresso)
        if os.path.getsize(caminho_zip + u".parcial") > _LIMITE_ZIP:
            raise _Falha(u"O pacote é maior do que o esperado; descartado.")
        os.rename(caminho_zip + u".parcial", caminho_zip)

        progresso(u"verificando")
        if not _assinatura_confere(caminho_zip, assinatura):
            raise _Falha(u"A assinatura do pacote não confere; ele foi descartado e nada foi aplicado.")

        os.makedirs(preparo)
        manifesto, arquivos = _extrair(caminho_zip, preparo)
        erro = validar_manifesto(manifesto, dados[u"nome"], plugin_versao.versao_instalada(),
                                 plugin_versao.base_instalada())
        if erro:
            raise _Falha(erro)

        progresso(u"aplicando")
        reinicio, motivos = _aplicar(preparo, arquivos, plugin_versao.raiz_da_extensao(), dados[u"versao"])
    finally:
        # Pacote e preparo não ficam no disco: uma só versão, a instalada.
        if os.path.isfile(caminho_zip):
            os.remove(caminho_zip)
        for resto in (caminho_zip + u".parcial",):
            if os.path.isfile(resto):
                os.remove(resto)
        if os.path.isdir(preparo):
            shutil.rmtree(preparo, True)

    return {u"ok": True, u"estado": u"aplicada", u"versao": dados[u"versao"], u"reinicio": reinicio,
            u"motivos": motivos}
