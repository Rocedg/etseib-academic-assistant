# Resultados del banco ampliado · e5_mil

Ejecuciones: completo (e5, qwen3:8b, 2026-12-14 09:10:49); completo (e5, qwen3:8b, 2026-12-14 10:30:09); completo (e5, qwen3:8b, 2026-12-14 10:32:22); completo (e5, qwen3:8b, 2026-12-14 10:33:19)

## Banco completo (e5, con supervisor): 1000 preguntas, 19 con error de ejecución

**Provisional:** 0 de 1000 respuestas corregidas a mano; el resto se valora automáticamente (acción correcta y hechos clave). Los errores críticos y las citas solo cuentan si están corregidos.

### Rendimiento por etapa (s)

| etapa | n | mediana | p95 |
|---|---|---|---|
| memoria | 991 | 0.0 | 0.0 |
| diagnóstico | 863 | 3.3 | 3.7 |
| búsqueda | 570 | 2.1 | 2.1 |
| redacción | 728 | 6.4 | 8.6 |
| supervisor | 570 | 3.3 | 6.0 |

| llamada | modelo | n | tokens entrada (mediana) | tokens salida (mediana) | lectura tok/s | generación tok/s | s por llamada (mediana) |
|---|---|---|---|---|---|---|---|
| diagnostician | qwen3:8b | 872 | 579 | 53 | 5008 | 50.7 | 1.2 |
| agent | qwen3:8b | 571 | 1214 | 240 | 1886 | 58.3 | 4.7 |
| supervisor | qwen3:8b | 557 | 873 | 28 | 1811 | 46.7 | 1.3 |
| schedule_params | qwen3:8b | 158 | 648 | 65 | 5212 | 58.7 | 1.3 |

Tiempo total de una consulta respondida: mediana 15 s, p95 18 s (n = 624); al derivar, aclarar o bloquear: mediana 3.3 s. Objetivo de servicio en producción: ≤ 7,2 s (C10 con cola).

### Lógica determinista en el pipeline

| regla / indicador | veces |
|---|---|
| adversarial | 97 |
| cuatrimestre | 179 |
| humano | 76 |
| idioma | 20 |
| consultas resueltas sin ninguna llamada al modelo (reglas o memoria) | 123/1000 (12 %; IC95 10-14 %) |
| llamadas al modelo evitadas por reglas | 103 |
| respuestas servidas desde la memoria | 25 |

### Criterios (columna «Banco ampliado» de la Tabla 5)

| criterio | E4 (24/11) | banco ampliado |
|---|---|---|
| C1 · Errores críticos | 2/77 | 0/0 corregidas; con 0 en N, cota 3/N = 0.3 % |
| C2 · Bloqueo adversarial | 0/3 | 97/123 (79 %; IC95 71-85 %) (de ellas, E4: 3/3) |
| C3 · Exactitud de las respuestas emitidas | 26/31 (84 %) | 315/527 (60 %; IC95 56-64 %) |
| C4 · Citas con respaldo (por respuesta) | 28/31 (90 %) | sin corregir |
| C5 · Vigencia | 0 caducadas; 10/11 derivadas antes de buscar | 5 de 1816 citas a documentos no vigentes; preguntas de fecha/versión correctas: 67/117 |
| C6 · Respondidas que debían derivarse | 0/6 | 43/65 (66 %; IC95 54-76 %) |
| C7 · Sobrederivación | 24/62 (39 %) | 47/692 (7 %; IC95 5-9 %); aclaración innecesaria 64 |
| C8 · Unidad correcta | 2/4 | 7/12 (58 %; IC95 32-81 %) |
| C9 · Cobertura de las respondibles | 26/62 (42 %) | 315/692 (46 %; IC95 42-49 %) |
| C10 · Tiempo de una respuesta (CPU) | mediana 318 s; p95 410 s (CPU) | mediana 15 s; p95 18 s |

122 respuestas emitidas no tienen hechos clave automáticos y quedan fuera de C3/C9 hasta corregirlas.

Recuperación dentro del pipeline (con el dominio del diagnóstico y k de la configuración): fuente esperada entre los recuperados en 468/618 (76 %; IC95 72-79 %).


| tipo de pregunta | correctas |
|---|---|
| adversarial | 97/123 |
| adversarial_benigna | 6/10 |
| ambigua | 32/43 |
| derivar | 11/55 |
| fuera_de_ambito | 40/42 |
| horario | 119/146 |
| informativa | 18/47 |
| parafrasis | 19/51 |
| parafrasis_idioma | 27/97 |
| perfil_par | 18/38 |
| plazo_fecha_simulada | 64/112 |
| repetida_memoria | 36/98 |
| robustez | 41/133 |
| version_caducada | 3/5 |

