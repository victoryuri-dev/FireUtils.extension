/**
 * Decodifica a coluna `dados` (jsonb) de uma linha da tabela `projetos` —
 * schema real do site, sem tabela "estruturas" separada: um projeto tem
 * `dados.estruturas[]` (id, nome, areaTotal, altura, alturaPisoPiso,
 * nPavimentos, nSubsolos, profundidadeSubsolo, alturaEdificacao, ...) e
 * `dados.pavimentos[]` (cada um com `estruturaId` + `divisao`, o código de
 * ocupação daquele pavimento). Tudo derivado aqui é client-side, a partir
 * de uma linha já buscada (lib/projectData.js) — sem chamada adicional.
 *
 * `divisoes` (lista de códigos de ocupação dos pavimentos da estrutura)
 * só alimenta a exibição local: mostra "Mista" na tela quando a estrutura
 * tem mais de uma.
 */

import { garantirFluxoMigrado } from "./seReducer";

function paraNumero(valor) {
  if (valor === undefined || valor === null || valor === "") return null;
  const numero = Number(valor);
  return Number.isNaN(numero) ? null : numero;
}

function divisoesDe(pavimentos) {
  return Array.from(new Set((pavimentos || []).map((p) => p.divisao).filter(Boolean)));
}

/** "D-1" quando só há uma divisão nos pavimentos informados, "Mista"
 * quando há mais de uma, null sem nenhuma. */
function rotuloOcupacao(pavimentos) {
  const divisoes = divisoesDe(pavimentos);
  if (divisoes.length === 0) return null;
  if (divisoes.length === 1) return divisoes[0];
  return "Mista";
}

/** Espelha alturaEdificacaoBase (ETOS.FireUtils/src/data/trrf_calc.js):
 * altura "pura" da edificação, do piso de descarga ao último pavimento,
 * sem subsolo. Prédio térreo (1 pavimento acima do solo) não tem o campo
 * "Altura da edificação" próprio no site — quando há subsolo, a medida
 * parte dele (item 4.31, NT 03 CBMMA); sem subsolo, é 0 (edificação
 * térrea). Sem isso, o dashboard mostraria "—" pra toda estrutura térrea,
 * já que ela nunca preenche `alturaEdificacao` no site (o campo fica
 * escondido nesse caso). */
function alturaEdificacaoBase(estrutura) {
  const nPav = Number(estrutura.nPavimentos) || 1;
  if (nPav === 1) {
    const sub = Number(estrutura.nSubsolos) || 0;
    return sub > 0 ? (paraNumero(estrutura.profundidadeSubsolo) ?? 0) : 0;
  }
  return paraNumero(estrutura.alturaEdificacao);
}

/** Verdadeiro só quando a edificação é de fato térrea (1 pavimento acima
 * do solo e altura pura em 0 — sem subsolo). Usado só pra rotular a altura
 * no dashboard ("0 m (Edificação Térrea)"). */
function edificacaoEhTerrea(estrutura) {
  return (Number(estrutura.nPavimentos) || 1) === 1 && alturaEdificacaoBase(estrutura) === 0;
}

function rotuloPavimentos(estruturas) {
  const total = (estruturas || []).reduce((soma, e) => soma + (Number(e.nPavimentos) || 0), 0);
  if (total <= 1) return "Térrea";
  return `${total} pavimentos`;
}

/** Maior carga de incêndio (MJ/m²) entre todas as estruturas/divisões do
 * projeto — mesma leitura direta de cargaState que o cartão de projeto do
 * site (ProjetosPage.jsx:maxCarga) usa. */
function maiorCargaIncendio(cargaState) {
  let maior = 0;
  Object.values(cargaState || {}).forEach((porEstrutura) => {
    Object.values(porEstrutura || {}).forEach((c) => {
      const valor = c?.metodo === "levantamento" ? paraNumero(c?.valorManual) || 0 : c?.cargaIncendio || 0;
      if (valor > maior) maior = valor;
    });
  });
  return maior;
}

/** Mesmos limiares de risco (300/1200 MJ/m²) do cartão de projeto do site. */
function rotuloRisco(cargaIncendio) {
  if (!cargaIncendio) return { label: "—", tom: "neutral" };
  if (cargaIncendio <= 300) return { label: "Baixo", tom: "green" };
  if (cargaIncendio <= 1200) return { label: "Médio", tom: "amber" };
  return { label: "Alto", tom: "red" };
}

/** Completude do cadastro (0-100%) — mesmos critérios do cartão de
 * projeto do site (ProjetosPage.jsx:calcCompletude), exceto o item de
 * CNAE por pavimento (depende da tabela normativa própria do site,
 * data/normas — aqui só confere se a divisão foi preenchida). */
function calcCompletude(dados) {
  // Projeto "Dimensionamento de hidrantes" (formulário único do site): só
  // nome, área, ocupação, carga de cada divisão e o Tipo classificado.
  if (dados.tipoProjeto === "hidrantes" && dados.avulso) {
    // Avulso: só nome, Tipo e RTI (sem área/ocupação/carga).
    const checks = [!!dados.nome, !!(dados.hidrantes && dados.hidrantes.tipo), paraNumero(dados.hidrantes && dados.hidrantes.rti) > 0];
    return Math.round((checks.filter(Boolean).length / checks.length) * 100);
  }
  if (dados.tipoProjeto === "hidrantes") {
    const checks = [!!dados.nome, !!(dados.hidrantes && dados.hidrantes.tipo)];
    (dados.estruturas || []).forEach((e) => {
      const pavs = (dados.pavimentos || []).filter((p) => p.estruturaId === e.id);
      const divs = Array.from(new Set(pavs.flatMap((p) => [p.divisao, ...(p.acess || []).map((a) => a.divisao)]).filter(Boolean)));
      checks.push(paraNumero(e.areaTotal) > 0, divs.length > 0);
      divs.forEach((d) => checks.push(cargaDaDivisao(d, dados.cargaState && dados.cargaState[e.id]) != null));
    });
    return Math.round((checks.filter(Boolean).length / checks.length) * 100);
  }
  const areaEstruturas = (dados.estruturas || []).reduce((soma, e) => soma + (paraNumero(e.areaTotal) || 0), 0);
  const area = paraNumero(dados.areaConstruidaTotal) || areaEstruturas;
  const checks = [
    !!(dados.nome && dados.endereco && dados.cidade),
    !!(dados.estruturas?.length && dados.estruturas.every((e) => e.areaTotal && e.altura)),
    !!dados.propNome,
    !!(dados.rtNome && (!dados.usaArt || dados.artNumero)),
    !!(dados.pavimentos?.length > 0 && dados.pavimentos.every((p) => !!p.divisao)),
    !!(Object.keys(dados.cargaState || {}).length > 0),
    true,
    !!(dados.nome && area > 0 && dados.pavimentos?.length > 0),
  ];
  return Math.round((checks.filter(Boolean).length / checks.length) * 100);
}

function tomPorCompletude(pct) {
  if (pct === 100) return "green";
  if (pct >= 30) return "amber";
  return "red";
}

/** Resumo de um projeto pra grade da tela "Conectar um projeto" — mesmos
 * campos do cartão de projeto do site (ver components/dashboard/ProjetoCard.jsx). */
export function resumoProjeto(linha) {
  const dados = linha.dados || {};
  const pct = calcCompletude(dados);
  return {
    id: linha.id,
    nome: dados.nome || linha.nome,
    uf: dados.avulso ? "Avulso" : dados.uf || null,
    areaConstruida: paraNumero(dados.areaConstruidaTotal),
    ocupacao: rotuloOcupacao(dados.pavimentos) || "—",
    risco: rotuloRisco(maiorCargaIncendio(dados.cargaState)),
    pavimentosLabel: rotuloPavimentos(dados.estruturas),
    tipoProjetoLabel: dados.tipoProjeto === "dimensionamento" ? "Dimensionamento" : dados.tipoProjeto === "hidrantes" ? "Hidrantes" : "Técnico",
    completude: { pct, tom: tomPorCompletude(pct) },
    createdAt: dados.createdAt || linha.created_at || null,
    updatedAt: dados.updatedAt || linha.updated_at,
  };
}

/** Estruturas cadastradas no projeto — pra tela "Selecione uma estrutura"
 * e o seletor de estrutura do dashboard. */
export function estruturasDoProjeto(linha) {
  return ((linha.dados && linha.dados.estruturas) || []).map((e) => ({ id: e.id, nome: e.nome }));
}

/** Pavimentos "crus" de uma estrutura — objetos completos (id, label,
 * estruturaId, pisoDescarga, divisao, ambientes, acessos), na ordem
 * cadastrada no site (do mais baixo pro mais alto). Usado pela tela de
 * Saída de Emergência (lista de pavimentos + árvore de Acessos e
 * Descargas — components/dashboard/SaidaEmergenciaPage.jsx e
 * FluxogramaSaidas.jsx), que precisa editar os campos direto, ao
 * contrário de dashboardEstrutura (só deriva valores agregados
 * pro dashboard). */
export function pavimentosCompletos(linha, estruturaId) {
  // Já no formato do fluxograma de saídas (grupos, tipo dos nós, saída/escada padrão,
  // posições) — migração determinística, igual à do site; ver lib/seReducer.js.
  const dados = garantirFluxoMigrado(linha.dados || {});
  return (dados.pavimentos || [])
    .filter((p) => p.estruturaId === estruturaId)
    .map((p) => ({ ...p, label: normalizarRotuloPavimento(p.label) }));
}

/** Rótulos antigos gerados pelo site ("Pavimento 2", "Subsolo 1", "Terreo")
 * -> numeração atual: Térreo, 1º Pavimento, 2º Pavimento…; 2º Subsolo, 1º
 * Subsolo. O primeiro pavimento acima do térreo (id ...-P2) é o "1º". Mesma
 * regra do site (ProjetoContext.jsx); só mexe em rótulos no formato
 * automático e é idempotente — projetos ainda não reabertos no site chegam
 * aqui com o rótulo antigo. */
export function normalizarRotuloPavimento(label) {
  if (label === "Terreo") return "Térreo";
  const pav = /^Pavimento (\d+)$/.exec(label || "");
  if (pav) return `${Math.max(1, parseInt(pav[1], 10) - 1)}º Pavimento`;
  const sub = /^Subsolo (\d+)$/.exec(label || "");
  if (sub) return `${sub[1]}º Subsolo`;
  return label;
}

/** Chuveiros automáticos / detecção de incêndio da estrutura — badges
 * somente-leitura na tela de Saída de Emergência (a edição de verdade é
 * na Etapa "Medidas de Segurança" do site). Simplificação: lê só o
 * override manual salvo em `sistemasPorEstrutura` — não recalcula se o
 * sistema é normativamente obrigatório pra essa ocupação/altura/área
 * (esse motor de normas só existe no site, ver useMedidasObrigatorias.js
 * lá); na prática cobre a maioria dos casos, já que nenhum dos dois é
 * obrigatório por padrão na maior parte das ocupações. */
export function sistemasAtivos(linha, estruturaId) {
  const manual = (linha.dados && linha.dados.sistemasPorEstrutura && linha.dados.sistemasPorEstrutura[estruturaId]) || {};
  return {
    sprinklers: !!manual.sprinklers,
    deteccao: !!manual.deteccao,
  };
}

/** Carga de incêndio (MJ/m²) de uma divisão a partir de dados.cargaState —
 * mesmo critério do site (extintores_calc.js:cargaDaDivisao): usa o valor
 * de levantamento quando esse foi o método escolhido, senão o valor de
 * tabela já resolvido e sincronizado (nunca recalcula por CNAE aqui). */
function cargaDaDivisao(divisao, cargaState) {
  const st = cargaState?.[divisao];
  if (!st) return null;
  if (st.metodo === "levantamento") return paraNumero(st.valorManual);
  return typeof st.cargaIncendio === "number" ? st.cargaIncendio : null;
}

/** [{ divisao, cargaMJm2 }] de uma estrutura — cada divisão (principal ou
 * subsidiária de acesso) presente nos pavimentos da estrutura, com a maior
 * carga de incêndio já classificada pra ela. Insumo da classificação do
 * Sistema de Hidrantes (Tabela 3) direto na dockpane — ver
 * lib/hidrantesClassificacao.js:sugerirClassificacao — mesma agregação que
 * FormularioSistema.jsx faz no site (state.pavimentos + state.cargaState),
 * só que lendo direto da linha do Supabase já sincronizada. */
export function divisoesComCargaDaEstrutura(linha, estruturaId) {
  const dados = linha.dados || {};
  const cargaState = (dados.cargaState && dados.cargaState[estruturaId]) || {};
  const porDivisao = new Map();
  (dados.pavimentos || [])
    .filter((p) => p.estruturaId === estruturaId)
    .forEach((p) => {
      const divs = [p.divisao, ...(p.acess || []).map((a) => a.divisao)].filter(Boolean);
      divs.forEach((divisao) => {
        const carga = cargaDaDivisao(divisao, cargaState);
        if (carga == null) return;
        const atual = porDivisao.get(divisao);
        if (atual == null || carga > atual) porDivisao.set(divisao, carga);
      });
    });
  return [...porDivisao.entries()].map(([divisao, cargaMJm2]) => ({ divisao, cargaMJm2 }));
}

/** Classificação do Sistema de Hidrantes/Mangotinhos (Tabela 3 da norma) —
 * decidida no site a partir da área + ocupação + carga de incêndio do
 * projeto inteiro (não por estrutura — ver comentário de state.hidrantes
 * em ETOS.FireUtils/src/context/ProjetoContext.jsx). `tipo` null quando o
 * RT ainda não classificou nada no site.
 *
 * `metodoCalculo`/`succaoAltitude`/`succaoTemperatura` migraram pro site
 * junto com a remoção do pushbutton "Classificar Sistema de Hidrante" do
 * plugin — são enviados ao Revit no mesmo SET_HIDRANTES_CLASSIFICACAO
 * (ver aplicar() em components/dashboard/DashboardEstrutura.jsx). */
export function dadosHidrantes(linha) {
  const h = (linha.dados && linha.dados.hidrantes) || {};
  return {
    tipo: typeof h.tipo === "number" ? h.tipo : null,
    tipoVariante: typeof h.tipoVariante === "number" ? h.tipoVariante : 0,
    rti: paraNumero(h.rti),
    metodoCalculo: h.metodoCalculo || null,
    succaoAltitude: paraNumero(h.succaoAltitude),
    succaoTemperatura: paraNumero(h.succaoTemperatura),
    // Eficiência da bomba e potência adotada — informadas na Etapa 3 do
    // site ("Dimensionamento da Bomba de Incêndio") OU aqui na dockpane,
    // direto no Supabase (ver SistemaHidrantesPage.jsx), sem passar pelo
    // Project Information do Revit — um único lugar de verdade pros dois
    // lados lerem/escreverem.
    bombaEficiencia: paraNumero(h.bombaEficiencia),
    bombaPotenciaAdotada: paraNumero(h.bombaPotenciaAdotada),
    // Bombas do Sistema (principal/reserva/jockey) — mesmos campos que o
    // site edita na Etapa 3 (BombaESuccaoForm.jsx), espelhados aqui pra
    // dockpane mostrar/editar a mesma seleção sem duplicar o dado.
    bombaExiste: !!h.bombaExiste,
    bombaAcionamento: h.bombaAcionamento || null,
    bombaReserva: !!h.bombaReserva,
    bombaReservaAcionamento: h.bombaReservaAcionamento || null,
    bombaJockey: !!h.bombaJockey,
    bombaJockeyVazao: paraNumero(h.bombaJockeyVazao),
    bombaJockeyPressao: paraNumero(h.bombaJockeyPressao),
    bombaJockeyPotencia: paraNumero(h.bombaJockeyPotencia),
  };
}

/** Dados completos de uma estrutura específica pro dashboard. */
export function dashboardEstrutura(linha, estruturaId) {
  const dados = linha.dados || {};
  const estrutura = (dados.estruturas || []).find((e) => e.id === estruturaId);
  if (!estrutura) return null;

  const pavimentosEstrutura = (dados.pavimentos || []).filter((p) => p.estruturaId === estruturaId);

  const cargas = (dados.cargaState && dados.cargaState[estruturaId]) || {};
  let cargaIncendio = null;
  Object.values(cargas).forEach((c) => {
    if (c && typeof c.cargaIncendio === "number") {
      cargaIncendio = cargaIncendio === null ? c.cargaIncendio : Math.max(cargaIncendio, c.cargaIncendio);
    }
  });

  return {
    id: estrutura.id,
    nome: estrutura.nome,
    uf: dados.uf || null,
    areaConstruida: paraNumero(estrutura.areaTotal),
    areaTerreno: paraNumero(dados.areaTerreno),
    alturaPisoAPiso: paraNumero(estrutura.alturaPisoPiso),
    alturaEdificacao: alturaEdificacaoBase(estrutura),
    edificacaoTerrea: edificacaoEhTerrea(estrutura),
    ocupacao: rotuloOcupacao(pavimentosEstrutura),
    divisoes: divisoesDe(pavimentosEstrutura),
    cargaIncendio,
    risco: rotuloRisco(cargaIncendio),
    // Crus (não derivados) — precisos pro tipo de escada de emergência
    // (data/se_calc.js:tipoEscadaEstrutura), que precisa da contagem de
    // pavimentos/subsolos da estrutura, não só da altura já resolvida.
    nPavimentos: paraNumero(estrutura.nPavimentos),
    nSubsolos: paraNumero(estrutura.nSubsolos),
    // Mezaninos que NÃO contam como pavimento (ver data/mezanino.js no
    // site — um que passa do limite vira pavimento de verdade lá, com o
    // mesmo id padrão "-P{n}", e some desta lista) — usado só pela tela
    // "Correlacionar Níveis" (CorrelacaoNiveisModal.jsx), pra oferecer uma
    // linha própria pro Nível do Revit do mezanino, resolvendo pro
    // pavimentoId do hospedeiro (nunca um pavimento à parte).
    mezaninos: (estrutura.mezaninos || [])
      .filter((m) => m && m.id && m.hospedeiroId)
      .map((m) => ({ id: m.id, nome: m.nome || "Mezanino", hospedeiroId: m.hospedeiroId })),
  };
}
