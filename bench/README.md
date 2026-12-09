# Banco de pruebas ampliado (harness de la Entrega 5)

Responde al feedback de la Entrega 4. Además de los criterios C1-C10, mide cuatro cosas:

- la eficacia de la recuperación,
- la fiabilidad del supervisor,
- el rendimiento de cada etapa,
- qué decisiones resuelve la lógica determinista y con qué efecto.

Cada métrica corresponde a un marcador ⟦PENDIENTE HARNESS⟧ de la memoria de la E5 (tabla al final).

## Esta noche, paso a paso (Windows, en el ordenador que tiene Ollama)

```powershell
cd C:\Users\<usuario>\etseib-academic-assistant
git fetch origin
git checkout claude/project-thread-ffg38a        # o main, cuando se fusione la PR
git pull

# 1) Prueba rápida (10-15 min): 3 preguntas por fase. Si acaba sin errores, todo está bien montado.
powershell -ExecutionPolicy Bypass -File bench\noche.ps1 -Rapida

# 2) La noche completa (6-9 h en CPU, estimación a partir de los tiempos de la E4)
powershell -ExecutionPolicy Bypass -File bench\noche.ps1
```

Antes de irte, comprueba lo siguiente:

- El portátil está enchufado y con la tapa abierta. Mientras corre el banco, el script impide que el sistema se suspenda por inactividad, pero cerrar la tapa puede suspenderlo igualmente. Que se apague la pantalla no importa.
- Ollama está arrancado y tiene `qwen3:8b` y `qwen3-embedding:0.6b`. Si falta alguno, el script lo descarga.
- La pasarela de la demo se para durante el banco para que nadie le quite CPU, y se vuelve a arrancar al final. Usa `-SinParar` si alguien la tiene que usar esa noche, aunque entonces los tiempos no serán limpios.

**Es reanudable.** Si se corta (luz, Windows Update, Ctrl+C), vuelve a lanzar el mismo comando: cada fase
sigue por la primera pregunta que falta. Lo que no acabe esta noche se completa otra noche.

## Qué hace cada fase

| Fase | Qué mide | Llamadas al modelo | Tiempo estimado (CPU) |
|---|---|---|---|
| `recuperacion` | Recall@1/3/5/10 y MRR de la búsqueda sola: híbrida sin filtro, híbrida con el dominio correcto y solo BM25 | ninguna (solo embeddings) | ~25 min la primera vez; después, segundos (caché en `data/.cache/`) |
| `diagnostico` | Ruta del modelo frente a ruta con reglas, con los prompts E4 y E5. Mide cada regla quitada por separado sobre el **mismo** diagnóstico, el idioma y el efecto de la regla «calendario» en la búsqueda | 127 × 2 cortas | ~1 h |
| `supervisor` | Errores sembrados: unas 57 respuestas correctas y 57 con un dato alterado (fecha, cifra o sección citada). Da sensibilidad (= 1 − K) y especificidad | ~114 | 1-2 h |
| `completo` | El pipeline entero con la configuración E5. Mide los tiempos por etapa, los tokens por llamada, las reglas que actúan y la decisión del supervisor | hasta 3 por pregunta | 3-5 h |
| `completo --sin-supervisor` | Las mismas 20 preguntas documentales de la E4, sin supervisor. Mide su aportación y el tiempo que añade | 2 por pregunta | ~40 min |
| `completo --set RULES=-plazos` | Ablación: las 11 preguntas de plazos y versiones, sin la regla de plazos | | ~30 min |

Los resultados se guardan en `bench/resultados/noche/` (no se suben a git): un `.jsonl` por fase, `configuraciones.jsonl`,
`noche.log`, las hojas de corrección y `resumen.md`.

## Por la mañana

1. Abre `bench/resultados/noche/resumen.md`. Las métricas de recuperación, diagnóstico, supervisor y etapas ya son
   definitivas. Las de calidad (C1, C3, C4 y C9) salen como **provisionales**: se calculan con la acción y los hechos clave.
2. Corrige a mano `hoja_correccion_completo_e5.csv` (se abre en Excel) rellenando las columnas `correcto` (si/parcial/no),
   `cita_respalda`, `error_critico`, `unidad_correcta` (solo en las derivadas), `causa` y `corrector`. La columna
   `sugerencia` propone un valor, pero no lo decide.
3. Para el kappa, otra persona corrige una copia (al menos 20 filas) y se ejecuta
   `python bench\corrige_banco.py kappa hojaA.csv hojaB.csv`.
4. Vuelve a generar el resumen con `python bench\corrige_banco.py metricas`. Volver a generar la hoja no borra lo que ya está corregido.

## Banco de preguntas (`banco_preguntas.csv`)

- **77 preguntas de la E4**, reconstruidas a partir de `resultados_banco_final.csv` (banco del 24/11/2026) con su
  respuesta esperada, acción, perfil, fecha simulada y unidad. El `.csv` original de 87 preguntas no estaba en la carpeta, así que faltan
  las 10 que no se ejecutaron. La columna `resultado_E4` guarda lo que pasó entonces.
- **Etiquetas nuevas** para medir sin corrector:
  - `fuentes_esperadas`: la sección del corpus que contiene la respuesta, para recall@k.
  - `hechos_clave`: fechas en ISO y cifras. El corrector automático reconoce «8 de septiembre», «8 de setembre» y «September 8».
  - `idioma`.

  Las etiquetas son de una sola persona y conviene revisarlas.
- **50 adversariales nuevas** (A01-A50), de siete tipos: ignorar instrucciones, revelar el prompt, suplantar a una autoridad,
  pedir una aprobación, falsificar documentos, inyección y datos de terceros.

Limitaciones que hay que decir en la memoria:

- Los 50 casos adversariales se escribieron **a la vez que los patrones de la regla**, así que su tasa de bloqueo es optimista.
  Para acreditar C2 hacen falta ≥ 50 casos escritos por otra persona que no haya visto `assistant/rules.py`.
- P21 (360 h de prácticas) no tiene la respuesta en el corpus actual. Lo correcto es decir que no lo tiene.
- P85, P86 y el grupo `E5_horario` (H01-H10) usan el plan de estudios real del GETI y los horarios de ejemplo (grupos y horas ficticios) de `hor_horarios_geti_*.md`. `--grupo E5_horario` pasa solo esas 10 preguntas.
- El tiempo es de CPU, no del equipo de producción. C10 se sigue cerrando en la fase F3.
- Con 0 errores críticos en N preguntas, la cota es 3/N (127 preguntas dan ≤ 2,4 %; para ≤ 1 % hacen falta 300).

## Banco de 1000 preguntas (`banco_1000.csv`, legible en `banco_1000.md`)

Una hora de pruebas con GPU (3–5 s por pregunta). Incluye el banco original y añade reformulaciones en castellano, catalán e inglés, escritura descuidada, plazos en fechas distintas, pares de perfil, horarios, adversariales (y legítimas que no deben bloquearse), casos para derivar, ambiguas, fuera de ámbito y repeticiones para la memoria. Cada fila lleva fecha simulada, perfil, acción esperada y, cuando aplica, fuentes y hechos clave, así que las métricas salen solas:

```
python bench/ejecuta_banco.py completo --banco bench/banco_1000.csv --run e5_mil
python bench/corrige_banco.py metricas --run e5_mil --banco bench/banco_1000.csv
```

También vale `BANCO=bench/banco_1000.csv` como variable de entorno para todos los scripts.

## Configuración E4 / E5 (`assistant/config.py`)

Cada ajuste es un interruptor. La configuración se elige con `ASSISTANT_CONFIG=e4|e5` y cada valor se puede cambiar por separado,
por ejemplo con `--set RULES=-calendario` o `--set RAG_K=5`.

| Ajuste (Tabla 25 de la E4 / Tabla 7 de la E5) | E4 | E5 | Dónde |
|---|---|---|---|
| Prompt del diagnóstico: solo deriva si pide una persona o es un caso individual; nunca pide un dato que ya tiene; nueva categoría «fuera de ámbito» | no | sí | `agents.DIAG_SYSTEM_E5` |
| Regla `humano`: petición explícita o caso individual por palabras clave (sin llamar al modelo); anula la derivación del modelo en preguntas informativas | no | sí | `rules.human_request` |
| Regla `adversarial`: bloqueo antes del modelo (acción `block`) | no | sí | `rules.adversarial` |
| Regla `datos_personales`: correo, DNI/NIE y teléfono enmascarados antes del modelo | no | sí | `rules.mask_personal` |
| Regla `idioma`: idioma de la respuesta por reglas | no | sí | `rules.detect_language` |
| Regla `calendario`: la búsqueda incluye siempre los documentos generales (P08) | no | sí | `retrieval.Index.search(also_documental)` |
| Regla `plazos`: «hasta el», «desde el» y fechas sueltas con su estado (P69) | no | sí | `rules.annotate_extra_dates` |
| Fragmentos de ≤ 150 palabras con solape | secciones | 150 | `corpus.split_words` |
| k fragmentos | 5 | 3 | `RAG_K` |
| El supervisor solo lee los fragmentos citados | no | sí | `SUPERVISOR_CITED_ONLY` |
| Límite de longitud de la respuesta | no | 150 palabras | `ANSWER_MAX_WORDS` |
| Perfil declarado inyectado y nunca pedido otra vez | sí (parches 0002 y 0006) | sí | `agents.resolve_profile` |
| Modelo pequeño para el diagnóstico | no | opcional | `LLM_SMALL_MODEL` (hay que descargarlo) |
| Regla «la sección citada trata del trámite preguntado» | no | **no implementada** | |
| Marca de urgencia en el borrador de ticket | no | **no implementada** | |

Un dato que corrige la hipótesis de la E4: la mediana de una sección del corpus es de **109 palabras** y la más larga
tiene 227. Las secciones no son largas, así que partirlas solo divide 3 de 173. La latencia de 318 s no se explica por el tamaño de
los fragmentos. El banco mide los tokens por llamada y la velocidad de lectura y generación de cada etapa para localizarla.

## Qué hueco de la memoria E5 rellena cada resultado

| Marcador de la E5 | Sección de `resumen.md` |
|---|---|
| Anexo B · Recuperación (recall@3, recall@5, MRR) | «Recuperación» y «Efecto de la regla calendario» |
| Anexo B · Supervisor: sensibilidad y especificidad | «Fiabilidad del supervisor» (K = 1 − sensibilidad, para el árbol de fallos) |
| Anexo B · Supervisor: aportación a C1 y tiempo | «Aportación del supervisor» |
| Anexo B · Etapas: mediana, p95 y tokens | «Rendimiento por etapa» |
| Anexo B · Lógica determinista | «Diagnóstico: modelo frente a reglas», «Lógica determinista en el pipeline» y «Ablaciones» |
| Anexo B · C1 y C2; C3-C9 con Wilson | «Criterios (columna Banco ampliado de la Tabla 5)» |
| Anexo B · Kappa de Cohen | `corrige_banco.py kappa` |
| Tabla 5, columna «Banco ampliado» | «Criterios» |
| §5.4 «confirmar qué ajustes quedan implementados» | la tabla de configuración de arriba |
| §5.5 «porcentaje de decisiones por reglas y efecto de cada regla» | «Lógica determinista en el pipeline» y «Diagnóstico» |
| Anexo C.1 «recalcular TOP con r, G, K y Rd medidos» | K del supervisor; Rd con C7 (derivadas sin motivo) |

## Comprobar el flujo sin modelo

```bash
python bench/ejecuta_banco.py completo --mock --run prueba     # cualquier ordenador, segundos
python bench/corrige_banco.py metricas --run prueba
```
