// extintoresCapacidadeMinima.js — capacidade extintora mínima e distância
// máxima a percorrer por classe de incêndio A/B, conforme o nível de risco
// (extintores portáteis).
//
// Os valores VARIAM por estado (ex.: MA e PB têm distâncias diferentes) e vêm
// da norma de Extintores do estado no Supabase (`capacidade_por_nivel`, ver
// normasCentral.js: getExtintoresNorma) — use `capacidadeDoNivel`. A tabela
// abaixo é só o último recurso, para uma norma que ainda não traz esse campo.
// Não confie nela para um estado específico.

export const CAPACIDADE_MINIMA_POR_RISCO = {
  A: {
    baixo: { capacidade: "2-A", distanciaMaxima: 25 },
    medio: { capacidade: "3-A", distanciaMaxima: 20 },
    alto: { capacidade: "4-A", distanciaMaxima: 15 },
  },
  B: {
    baixo: { capacidade: "20-B", distanciaMaxima: 15 },
    medio: { capacidade: "40-B", distanciaMaxima: 15 },
    alto: { capacidade: "80-B", distanciaMaxima: 15 },
  },
};

/** Capacidade extintora mínima (+ distância máxima a percorrer) para a
 * classe de incêndio informada ("A" ou "B"), dado o risco predominante
 * ("baixo"/"medio"/"alto") — ver CAPACIDADE_MINIMA_POR_RISCO acima. */
export function capacidadeMinimaPorRisco(risco, classeIncendio) {
  return CAPACIDADE_MINIMA_POR_RISCO[classeIncendio]?.[risco] ?? null;
}

/**
 * Capacidade mínima e distância máxima de uma classe ("A" ou "B") para o risco,
 * segundo a norma do estado do projeto. Quando o nível tem mais de uma opção
 * (ex.: PB, risco alto), vale a primeira. Cai na tabela fixa só se a norma não
 * trouxer `capacidade_por_nivel`.
 *
 * @param norma  retorno de getExtintoresNorma(uf)
 * @returns {{ capacidade: string, distanciaMaxima: number }|null}
 */
export function capacidadeDoNivel(norma, risco, classeIncendio) {
  const nivel = norma?.capacidade_por_nivel?.[risco];
  const entrada = Array.isArray(nivel) ? nivel[0] : nivel;
  return entrada?.[classeIncendio] ?? capacidadeMinimaPorRisco(risco, classeIncendio);
}
