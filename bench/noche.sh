#!/usr/bin/env bash
# Banco ampliado de la E5: todas las fases seguidas (Linux/macOS). En Windows, bench/noche.ps1.
#   bash bench/noche.sh            # noche completa
#   RAPIDA=1 bash bench/noche.sh   # 3 preguntas por fase, para comprobar que todo funciona
# Reanudable: si se corta, se vuelve a lanzar y cada fase sigue donde se quedó.
set -u
cd "$(dirname "$0")/.."
RUN=${RUN:-noche}; [ -n "${RAPIDA:-}" ] && RUN=prueba_rapida
OUT=bench/resultados/$RUN; mkdir -p "$OUT"; LOG=$OUT/noche.log
export LLM_BACKEND=ollama LLM_MODEL=${LLM_MODEL:-qwen3:8b} EMBEDDING_MODEL=${EMBEDDING_MODEL:-qwen3-embedding:0.6b} LLM_TIMEOUT=900
curl -sf localhost:11434/api/tags >/dev/null || { echo "Ollama no responde: arráncalo con 'ollama serve'"; exit 1; }
for m in "$LLM_MODEL" "$EMBEDDING_MODEL"; do curl -s localhost:11434/api/tags | grep -q "\"$m" || ollama pull "$m"; done
fase() { echo "$(date '+%F %T') FASE $*" | tee -a "$LOG"; python3 bench/ejecuta_banco.py "$@" --run "$RUN" ${RAPIDA:+--limite 3} 2>&1 | tee -a "$LOG"; }
fase recuperacion
fase diagnostico --prompts e4,e5
fase supervisor
fase completo --config e5
fase completo --config e5 --sin-supervisor --solo sin_supervisor
fase completo --config e5 --set RULES=-plazos --tipos plazo_fecha_simulada,version_caducada --tag sin_plazos
python3 bench/corrige_banco.py hoja --run "$RUN" | tee -a "$LOG"
python3 bench/corrige_banco.py hoja --run "$RUN" --nombre completo_e5_sinsup | tee -a "$LOG"
python3 bench/corrige_banco.py metricas --run "$RUN" | tee -a "$LOG"
echo "Listo: $OUT/resumen.md"
