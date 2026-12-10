# Revisor de artículos científicos con evidencia trazable

## Inicio rápido (4 pasos)

1. **Clonar** el repositorio: `git clone https://github.com/SusanCapellan/ai-robotix-paper-reviewer.git` y `cd ai-robotix-paper-reviewer`.
2. **Crear el entorno e instalar** (Python **3.12 o superior**; probado con 3.14.6 (todo el flujo) y 3.12.10 (instalación, carga de papers y pruebas)):
   ```powershell
   python -m venv .venv ; .\.venv\Scripts\Activate.ps1      # macOS/Linux: python3 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   ```
3. **Poner la clave** `GEMINI_API_KEY`: créala en <https://aistudio.google.com/apikey>, copia `.env.example` a `.env` y escribe `GEMINI_API_KEY=tu_clave`. **Hace falta facturación activa en esa cuenta de Google**: la cuota gratuita no alcanza (límites diarios muy bajos; el sistema avisa y degrada resultados).
4. **Un comando** (una carpeta con un subdirectorio por paper, o la carpeta de un solo paper):
   ```powershell
   python review.py --input <carpeta_con_papers>
   ```
   `--output` es opcional (por defecto `./output`); `--lang es` da los dossiers en español. El resultado queda en `output/<paper>/dossier.md` y `output/collection_summary.md`.

**Costo y tiempo aproximados por paper** (corrida en frío con los 5 papers de práctica, ver tabla más abajo): unos **0.64 USD** y **3.3 min** de media (máximo 0.96 USD y 4.0 min). **Una colección de 5 papers** cuesta unos **3.2 USD** y tarda unos **16 min** (los papers se revisan uno tras otro en esa medición); con `REVIEW_MAX_COST_USD=1.50` el sistema se detiene si un paper llegara a 1,50 USD.

---

Sistema en Python que revisa artículos científicos y **rastrea cada hallazgo hasta su fuente de evidencia**. Un solo comando:

```powershell
python review.py --input <carpeta_con_papers> --output <carpeta_salida> [--lang es|en]
```

Para cada paper escribe un dossier en Markdown con: (1) resumen ≤150 palabras, (2) afirmaciones principales numeradas, (3) veredicto por afirmación
(**Verified / Contradicted / Cannot be assessed**) con citas, (4) verificación de datos y código (qué se rehízo, qué falló, qué no se pudo ejecutar),
(5) informe de deficiencias (problemas documentados **separados** de información faltante), (6) preguntas a los autores y (7) recomendación
(**Accept / Minor revision / Major revision / Reject**) con nivel de confianza. Además escribe un resumen de la colección (`collection_summary.md`).

Principio de diseño: **el modelo propone, el código comprueba.** Toda cita se vuelve a buscar literalmente en el archivo fuente; lo que no aparece se descarta.
Toda comparación numérica, toda cifra en deficiencias/preguntas y las reglas de recomendación las decide código, no el modelo. Ante la duda, el sistema dice **Cannot be assessed**.

## Instalación y ejecución

```powershell
python -m venv .venv ; .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy .env.example .env      # y escribe tu clave:  GEMINI_API_KEY=...   (nunca se sube al repositorio)
python review.py --input ai-robotix-hackathon\AI_Robotix_Hackathon_Papers --output output --lang en
```

`--input` puede ser una carpeta con una subcarpeta por paper (`paper.pdf`, `README.md`, y opcionalmente `data/` y `supplements/`) o la carpeta de un solo paper.
Opciones: `--lang es|en` (idioma del dossier; las etiquetas de veredicto y recomendación nunca se traducen), `--only <texto>`, `--cache-dir`, `--no-cache`,
`--rerun-degraded`, `-v`. Salida en `<output>/<paper>/`: `dossier.md`, `review.json`, `metrics.json` (tiempo, tokens, costo, modelos pedidos y servidos, decisiones automáticas) y `repro/` (scripts de reproducción).

### Variables de entorno (sin claves en el código ni en el repositorio)
| Variable | Para qué |
|---|---|
| `GEMINI_API_KEY` | Única clave necesaria (entorno o archivo `.env`). El sandbox de reproducción no la hereda. |
| `REVIEW_FLASH_MODEL` / `REVIEW_STRONG_MODEL` | Cadena de modelos (separados por coma; el primero se usa, los demás son reserva) para extracción/reparación y para veredictos/reproducción/evaluación. |
| `REVIEW_MAX_COST_USD` | Tope duro de costo por paper (se detiene al alcanzarlo). |
| `REVIEW_MAX_PAPERS`, `REVIEW_MAX_CONCURRENCY`, `REVIEW_VERIFY_BATCH` | Paralelismo y tamaño de lote de verificación. |
| `REVIEW_REPRO_TIMEOUT`, `REVIEW_REPRO_MEM_MB`, `REVIEW_REPRO_MAX_CALLS` | Límites del módulo de reproducción. |
| `REVIEW_MINOR_DEV_REL`, `REVIEW_MINOR_DEV_PP` | Tolerancia de “desviación menor” (2 % relativo / 1 punto porcentual). |
| `REVIEW_SEED` | Semilla fija enviada en todas las llamadas (por defecto, un valor constante). Si se fija a propósito, entra en la clave de caché. |
| `REVIEW_THINK_*`, `REVIEW_*_IN_USD / OUT_USD`, `REVIEW_PDF_BACKEND` | Presupuestos de razonamiento, precios para estimar costo y lector de PDF. |

## Cómo funciona (pipeline por fases)

| Fase | Módulo | Qué hace | Modelo |
|---|---|---|---|
| 1. Lectura | `pdf_reader.py`, `sources.py`, `tabular.py` | PDF → bloques con página, sección y pie de tabla/figura (PyMuPDF detrás de una interfaz reemplazable). README, CSV, Excel (`.xlsx/.xls`, fila real de encabezados), `.rda/.rds`, texto y código → unidades citables por línea. Detecta si un CSV solo transcribe una tabla del paper. | — |
| 2. Afirmaciones | `claims.py` | Extrae resumen y afirmaciones principales **conservando su alcance** (grupos, tipos celulares, calificadores); deduplica por significado, prioriza resumen/conclusiones y liga cada archivo de datos a una afirmación. | rápido |
| 3. Veredictos | `verify.py`, `citations.py`, `repair.py`, `evidence_rules.py` | Verificación por lotes: busca evidencia en todo el paquete y emite veredicto con citas. El **validador de citas** comprueba por código que cada cita exista literalmente en su ubicación (normaliza espacios, guiones, ligaduras; admite bloques adyacentes). Si falla: **un** reintento de reparación; si sigue fallando, se descarta y la afirmación baja a Cannot be assessed. Cada cita es *author statement* o *primary evidence*; sin evidencia primaria la confianza máxima es Medium. | fuerte |
| 4. Reproducción | `reproduce.py`, `sandbox.py`, `compare.py`, `stats_checks.py`, `kofn.py` | El modelo escribe código para rehacer números con los datos; corre en un **subprocess aislado** (`python -I`, hook de auditoría, tiempo y memoria limitados, sin red ni claves). Código compara con tres niveles: *coincide* / *desviación menor* / *desviación material* (solo esta última puede contradecir). Chequeos deterministas (proporciones, OR e IC, estimación–IC–p, sumas, “k de N”). Si no se puede reproducir, se da el motivo concreto. | fuerte |
| 5. Evaluación | `assess.py`, `recommendation.py` | Deficiencias documentadas (cada una con cita validada) **separadas** de información faltante; preguntas a los autores; recomendación. Reglas por código (ver abajo). | fuerte |
| 6. Dossier y colección | `dossier.py`, `collection.py` | Markdown con los 7 apartados + anexo (modelos, tiempo, tokens, costo, citas) y resumen de la colección (contradicciones entre papers, datos compartidos —por hash de contenido—, pruebas adicionales). | fuerte |

### Cómo se tratan las figuras
El sistema **no analiza imágenes**: de las figuras solo se leen sus **leyendas** y el **texto** que el PDF contenga (títulos de ejes, etiquetas, números impresos), más los archivos de datos que acompañen al paper (p. ej. un CSV con los conteos de una figura, cuya cita se marca como *primary evidence*). Un resultado que solo aparezca como curva o imagen, sin leyenda ni datos en texto, **no se puede verificar** y el sistema lo declara en vez de interpretarlo.

Caché en disco de todas las respuestas (`cache/`, por modelo y prompt), medición de tiempo/tokens/costo por etapa, y paralelismo con `asyncio` (lotes de verificación, análisis de reproducción, papers).

### Reglas por código (no dependen del modelo)
- **Cita falsa = sin evidencia:** una cita que no existe literalmente se descarta; una afirmación sin cita válida no puede ser Verified.
- **Cifras respaldadas:** toda cifra (decimales o dos o más dígitos) en deficiencias y preguntas a los autores debe aparecer en una cita listada o en el texto fuente del paper; si no, la frase se quita (en las preguntas, se reformula sin la cifra o se quita).
- **Severidad con respaldo:** una deficiencia *major* exige citas que, por sí solas, **muestren** el problema (una comprobación independiente lo decide). Si no, pasa a *suspected* (“sospecha sin verificar”) y **no pesa** en la recomendación.
- **Recomendación coherente:** Accept solo sin Contradicted ni deficiencias con peso; Major revision solo con una deficiencia con peso o una contradicción material; Reject solo con ambas. Si el modelo propone otra cosa, el código ajusta y lo deja en `metrics.json` (`notes.recommendation_adjustment`) y en el racional del dossier.
- **Confianza de la recomendación:** máximo Medium salvo que al menos un resultado central se haya **recalculado de verdad** desde datos y no queden puntos sin resolver.
- **Contradicción solo por inferencia:** un Contradicted sin una cita que diga lo contrario de forma directa y explícita baja a Cannot be assessed; la discrepancia queda como deficiencia y como pregunta a los autores.
- **Redondeo y desviaciones:** si el redondeo del número de la afirmación explica la diferencia, no es Contradicted (va como imprecisión menor); las desviaciones menores se listan como deficiencia menor.
- **Mención = cita:** toda Tabla/Figura/Suplemento N que el razonamiento nombre debe estar entre las citas listadas.

## Modelos, proveedor y versiones
Proveedor: **Google Gemini API** (SDK `google-genai`). google-genai 3.8.0 · pydantic 2.14.4 · PyMuPDF 2.2 · Python 3.14.6. Sin herramientas de búsqueda ni grounding en ninguna llamada.

| Etapa | Modelo pedido | Modelo servido (`model_version` del proveedor) |
|---|---|---|
| `assess` | gemini-3.5-flash | gemini-3.6-flash |
| `extract_claims` | gemini-3.5-flash-lite | gemini-3.5-flash-lite |
| `issue_support` | gemini-3.5-flash | gemini-3.6-flash |
| `link_data_files` | gemini-3.5-flash-lite | gemini-3.5-flash-lite |
| `repair_citations` | gemini-3.5-flash-lite | gemini-3.5-flash-lite |
| `repro_fix` | gemini-3.5-flash | gemini-3.6-flash |
| `repro_plan` | gemini-3.5-flash | gemini-3.6-flash |
| `repro_review` | gemini-3.5-flash | gemini-3.6-flash |
| `rewrite_questions` | gemini-3.5-flash-lite | gemini-3.5-flash-lite |
| `verify_claim` | gemini-3.5-flash | gemini-3.6-flash |

El proveedor puede redirigir un nombre a otra versión (p. ej. pedir `gemini-3.5-flash` y recibir `gemini-3.6-flash`): cada llamada guarda ambos en `metrics.json` (`model`, `served_model`) y el dossier los muestra. Con claves de baja cuota o modelos no disponibles, el sistema rota a la cadena de reserva y **marca el resultado como degradado** (nunca Verified sin evidencia primaria, confianza máx. Medium); `--rerun-degraded` repite solo esas partes.

## Tiempo, costo y tokens por paper
Corrida en frío (caché vacía) `_old/output_cold_final` (carpeta `output/`), medidos por el propio sistema (`metrics.json`). Costo = **estimación** con precios de lista del proveedor.

| Paper | Tiempo (s) | Costo estimado (USD) | Llamadas | Tokens entrada | Tokens salida | Verified / Contradicted / Cannot be assessed | Recomendación (confianza) |
|---|---|---|---|---|---|---|---|
| 01_Meigs_2008_Type_2_Diabetes | 171 | 0.556 | 7 | 105,589 | 47,742 | 6 / 0 / 0 | Minor revision (high) |
| 02_Cohen_2018_CancerSEEK | 204 | 0.585 | 10 | 103,923 | 51,631 | 8 / 0 / 0 | Minor revision (medium) |
| 03_Strittmatter_1993_APOE_Alzheimers | 175 | 0.525 | 8 | 64,769 | 51,855 | 6 / 0 / 1 | Minor revision (medium) |
| 04_Parsons_2008_Glioblastoma | 185 | 0.578 | 7 | 86,947 | 54,286 | 8 / 0 / 0 | Minor revision (medium) |
| 05_Mathys_2019_Alzheimers_Single_Cell | 240 | 0.965 | 14 | 443,312 | 59,704 | 13 / 0 / 1 | Minor revision (medium) |
| **Total** | **975** | **3.208** | | **804,540** | **265,218** | | |

Esta es la corrida **en frío con el código congelado** (`CODE_SHA256.txt` guarda el hash de cada archivo del sistema, calculado antes de correr). Todas las llamadas fueron reales: ninguna salió de la caché. Por eso el tiempo y el costo son los de una ejecución desde cero.

**Cambios posteriores a esa corrida** (el resto del sistema no cambió; `CODE_SHA256.txt` guarda el hash actual): solo cambiaron las etiquetas ("Cannot be assessed"), los títulos de la sección 5 ("Reporting gaps"), el ID del paper en cada cita, los apartados del resumen de la colección, la regla de severidad para erratas (una corrección publicada por los autores es evidencia suficiente) y el valor por defecto de `--output`. Los dossiers se rehicieron con `scripts/rerender.py` a partir de los `review.json` y `metrics.json` de la corrida en frío (tiempos y costos son los de esa corrida); en el paper 01 las deficiencias se regeneraron con la caché para aplicar la regla de erratas. Después se añadió la regla de contradicción por inferencia: una afirmación del paper 03 y otra del paper 05 pasaron de Contradicted a Cannot be assessed (`scripts/rerender.py --no-llm`, sin llamadas nuevas al modelo; en el resumen de la colección solo se actualizaron esos conteos). La tabla de arriba muestra los veredictos actuales.

## Determinismo
Todas las llamadas al modelo usan **temperatura 0 y una semilla fija** (`REVIEW_SEED`), y las ejecuciones del sandbox no usan aleatoriedad. La API no garantiza resultados idénticos bit a bit, así que se midió (con una versión anterior del código, que ya tenía temperatura 0 y semilla fija): el mismo paper corrido dos veces en frío, cada una con su propia caché vacía, en paralelo:

| | Corrida A | Corrida B |
|---|---|---|
| Afirmaciones | 7 | 7 |
| Veredictos (V / C / CA) | 5 / 1 / 1 | 5 / 1 / 1 |
| Recomendación (confianza) | Minor revision (medium) | Minor revision (medium) |
| Deficiencias | 1 | 2 |
| Costo (USD) / tiempo (s) | 0.529 / 181 | 0.567 / 199 |

Lista de afirmaciones idéntica: **sí**; veredictos y confianza por afirmación idénticos: **sí**; preguntas a los autores idénticas: **no**; deficiencias idénticas: **no**.

## Fallo documentado
**Qué pasó.** En `_old/output_run7/04_Parsons_2008_Glioblastoma/review.json` la recomendación fue **Major revision** a causa de una deficiencia marcada *major*: «Discrepancy in TP53 pathway alteration counts and summary frequencies in Table 3 and main text». Descripción tal como quedó en el dossier: «In Table 3, individual tumor rows mark 19 out of 22 Discovery Screen samples (Br02X, Br03X, Br04X, Br06X, Br07X, Br08X, Br09P, Br10P, Br11P, Br12P, Br13X, Br14X, Br15X, Br17X, Br23X, Br25X, Br26X, Br27P, Br29P) as having TP53 mutations or deletions, and 20 out of 22 tumors as altered when including MDM2/MDM4 amplifications (Br05X, Br16X). However, the summary row at the bottom of Table 3 reports the fraction of tumors with altered TP53 as 0.55 (12/22) and the entire TP53 pathway as 0.64 (14/22). The text also cites 64% for the TP53 pathway alteration rate. The sample-level table entries directly contradict the reported summary proportions.». Sus citas validadas eran:
- `paper.pdf` p3.b7 (contradicts): «These alterations affected pathways in a majority of tumors (64%, 68%, and 50%, respectively) and in all cases but one, mutations within each tumor affected only a single»
- `paper.pdf` p10.b4 (contradicts): «0.55 0.05 0.05 0.64 0.27 0.09 0.09 0.05 0.50 0.14 0.14 0.45 0.68»

Las dos citas existen literalmente en el paper (el validador de citas las aceptó), pero **ninguna muestra la inconsistencia**: solo recogen las fracciones resumen (0,55 = 12/22 y 64 %), que son aritméticamente coherentes entre sí. Los datos por muestra que la descripción dice contrastar (cuántas muestras están alteradas, sus nombres) **no aparecen en ninguna de las citas**. En una corrida posterior (`_old/output_cold2`) el filtro de cifras quitó esa frase y quedó una descripción huérfana (“However, …”) con la etiqueta *major* intacta, y la recomendación seguía siendo Major revision. **Causa:** el validador comprueba que la cita *exista*, no que *demuestre* el problema, y la severidad no dependía de las citas.

**Síntoma relacionado: recomendación inestable.** Mismo paper (03) y mismos archivos de entrada, corridas distintas (el código cambió entre algunas de ellas, pero el modelo y los datos son los mismos):

| Corrida | Recomendación | Confianza | V / C / CA |
|---|---|---|---|
| `_old/output` | Accept | high | 8 / 0 / 0 |
| `_old/output_cold2` | Accept | medium | 7 / 0 / 0 |
| `_old/output_cold` | Minor revision | medium | 7 / 0 / 1 |
| `_old/output_cold_final` | Minor revision | medium | 6 / 1 / 0 |
| `_old/output_prefinal` | Minor revision | medium | 4 / 1 / 1 |
| `_old/output_run7` | Minor revision | high | 6 / 0 / 1 |
| `_old/output_warm` | Minor revision | medium | 7 / 0 / 1 |
| `output (final)` | Minor revision | medium | 6 / 0 / 1 |

**Corrección.** La severidad *major* ahora exige que las citas muestren el problema (comprobación independiente) y, si no, pasa a *suspected*; la recomendación Accept/Major/Reject se valida por código contra deficiencias con peso y contradicciones (`reviewer/recommendation.py`, `tests/test_recommendation.py`). Un segundo fallo, también real: el extractor ensanchó “oligodendrocytes, astrocytes, and microglia” a “non-neuronal cells” y el verificador, correctamente, contradijo la versión ensanchada; ahora la extracción exige conservar el alcance.

## Pruebas
`python tests/test_citations.py`, `test_reader.py`, `test_stats_checks.py`, `test_sandbox.py`, `test_batching_degraded.py`, `test_review_fixes.py`, `test_recommendation.py`. Ninguna usa la API ni PDFs reales. `python scripts/check_repo.py` comprueba que no se suban claves, papers, datos ni carpetas de salida.

## Limitaciones conocidas
- Aun con temperatura 0 y semilla fija, el modelo puede variar entre corridas (ver *Determinismo*): sobre todo en la redacción de deficiencias y preguntas. Las reglas por código limitan los casos más graves pero no lo eliminan.
- Muchos papers solo traen tablas resumidas: el re-análisis desde datos crudos suele no ser posible y el sistema lo declara en vez de adivinar.
- Etiquetas de sección y orden de lectura del PDF son heurísticos. No hay una segunda pasada de auditoría completa con modelo; la coherencia veredicto–cita–recomendación se impone por código.

## Cumplimiento de reglas, herramientas y licencias
- Sin búsqueda web ni grounding; sin buscar reseñas, réplicas, correcciones ni retractaciones: solo se usan los archivos entregados y los datos/código que el propio paper cita. La clave solo se lee de `GEMINI_API_KEY`. Los dossiers no se editan a mano.
- **Asistente de programación:** este código se desarrolló con **Claude Code** (modelo de Anthropic) como asistente; la autora dirigió, revisó y ejecutó el trabajo.
- **Licencia de PyMuPDF:** PyMuPDF se distribuye bajo **AGPL**. El lector de PDF está detrás de una interfaz (`pdf_reader.py`) y puede cambiarse a pdfplumber o pypdfium2 con `REVIEW_PDF_BACKEND`; quien redistribuya el sistema debe cumplir la AGPL o usar otra librería.
- **Datos:** este repositorio **no redistribuye papers, datos ni salidas completas** (están en `.gitignore`); los jueces ejecutan el sistema con sus propios archivos y su propia clave.
- **Créditos:** PyMuPDF, pandas, numpy, scipy, pydantic, openpyxl, xlrd, pyreadr, psutil, python-dotenv, google-genai. Sin código de terceros reutilizado más allá de estas librerías.

---

**English summary.** `python review.py --input <folder> --output <folder> [--lang es|en]` reviews each paper folder (`paper.pdf`, `README.md`, optional `data/`, `supplements/`) and writes a Markdown dossier per paper (summary, numbered claims, per-claim verdicts **Verified / Contradicted / Cannot be assessed** with citations, data-and-code verification, deficiencies kept apart from missing information, questions for the authors, and a recommendation **Accept / Minor revision / Major revision / Reject** with a confidence level) plus a collection summary. Every quote is re-checked literally against its source and discarded if it is not found; numeric comparisons, figure support in deficiencies/questions, issue severity and the recommendation are enforced by code, not by the model. Analyses are re-run in an isolated subprocess with a time limit. Uses the Gemini API only on the provided files: no web search, no grounding. Developed with Claude Code (Anthropic). PyMuPDF is AGPL-licensed and sits behind a replaceable interface. No papers or data are redistributed.
