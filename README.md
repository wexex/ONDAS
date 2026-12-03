# ONDAS v3 — Comandos de voz, escritura en directo y micrófono móvil local en Windows

Aplicación **100% local (cero internet en ejecución)** con un único icono en la bandeja del sistema de Windows (API nativa Win32 vía `ctypes`), diseñada para correr en CPU (`int8`, **0 VRAM**) sin interferir con entrenamientos o juegos en GPU:

- **Control por voz en 3 niveles (`ESCUCHAR > COMANDOS > ACCIONES`):** evita disparos accidentales y se gestiona desde el **Panel de Comandos** editable en vivo.
- **Escritura en directo palabra a palabra 100% español:** motor **NVIDIA FastConformer ES `int8`** vía `onnx-asr`, salida directa por `SendInput` Unicode sin tocar el portapapeles, minúsculas limpias y comandos en vivo (`deletrear`, `borrar eso`, `saltar línea`, `seleccionar todo`, `enviar`, `fin`).
- **Micrófono Móvil por navegador (0 instalaciones):** servidor HTTPS + WebSocket local integrado (`AudioWorklet` 16 kHz + `Wake Lock`) que permite usar uno o varios teléfonos por WiFi junto con el micro del PC con **balanceo automático en dB** hacia el micrófono más cercano y perfiles individuales en `microfonos.local.conf`.
- **Lectura en voz alta por selección (`reproducir` / `para`):** lee lo que selecciones con el ratón usando voz local `SAPI` offline (`20%–130% Boost`), restaurando tu portapapeles y con anti-eco automático.

---

## Niveles de comandos (`ESCUCHAR > COMANDOS > ACCIONES`)

1. **Nivel 1 — `ESCUCHAR` (icono azul):**
   - Solo atiende a la activación **`escuchar`** / **`escucha`** (o clic izquierdo en el icono).
   - Ignora cualquier acción (`escribir`, `copiar`, `pegar`, `enter`...) para no dispararse por error.
2. **Nivel 2 — `COMANDOS` (icono morado con punto verde):**
   - **`escribir`** (`escribir`, `escribe`, `dictar`, `decir`) → entra al Nivel 3 (`ESCRIBIR`).
   - **`copiar`** → `Ctrl+C`.
   - **`pegar`** → `Ctrl+V`.
   - **`enter`** (`enter`, `intro`, `enviar`) → pulsa `Enter`.
   - **`borrar`** (`borrar`, `borra`, `borrar palabra`, `deshacer`) → borra la última palabra (`Ctrl+Shift+Izquierda` + `Backspace`).
   - **`reproducir`** (`reproducir`, `lee`, `leer`, `hablar`) → lee en voz alta el texto seleccionado con el ratón (restaurando el portapapeles; si no hay selección, lee el portapapeles).
   - **`para`** (`para`, `parar`, `calla`, `stop`, `detener`) → detiene al instante la reproducción de voz en curso.
   - **`cambiar ventana`** (`cambiar ventana`, `cambia ventana`, `otra ventana`, `siguiente ventana`) → alterna de ventana (`Alt+Tab`) y auto-enfoca la caja de texto editable mediante Windows UI Automation.
   - **`seleccionar <app>`** (`seleccionar`, `ventana`, `ir a`, `pon` + nombre de ventana abierta, ej. *`seleccionar claude`*, *`seleccionar youtube`*, *`seleccionar terminal`*, *`seleccionar antigravity`*) → busca dinámicamente entre las ventanas abiertas, la trae al frente y auto-enfoca su caja de texto.
   - **Comandos personalizados** del Panel de Comandos (texto directo o atajos como `ctrl+z`, `tab`, `borrar`).
   - **`salir`** / **`cerrar micro`** (o clic izquierdo) → vuelve al Nivel 1 (`ESCUCHAR`).
3. **Nivel 3 — `ACCIÓN: ESCRIBIR` (icono rojo):**
   - Escribe en directo **palabra a palabra** donde esté el cursor (español puro, minúsculas limpias, sin tocar el portapapeles ni pulsar `Enter`).
   - **`borrar eso`** / **`borrar esto`** → borra solo la última palabra en vivo sin salir de la escritura.
   - **`saltar línea`** (`salto de línea`, `nueva línea`, `punto y aparte`) → inserta un salto de línea (`Shift+Enter`) sin enviar.
   - **`deletrear`** (`deletrea`, `letra por letra`) → convierte letras dictadas en español, números y símbolos (ej. *"ge i te hache u be"* → `github`) en una palabra pegada al pausar y vuelve automáticamente a escribir normal.
   - **`seleccionar todo`** (`selecciona todo`, `marcar todo`) → envía `Ctrl+A` sin salir de la escritura.
   - **`corregir eso`** / **`corregir esto`** (`corrige eso`, `corrige esto`) → corrige ortografía, tildes y repeticiones del texto seleccionado 100% en local sin perder el portapapeles y lo reemplaza al instante.
   - **`enviar`** (`envia`, `enviar esto`, `pulsar enter`, `dale enter`) → pulsa `Enter` sin teclear la palabra y sigue escribiendo.
   - **`fin envia`** (`fin enviar`, `envia y fin`, `enviar y fin`) → envía el mensaje (`Enter`) y sale al Nivel 2 (`COMANDOS`) de una sola vez.
   - **`fin`** (`fin`, `terminar`, `parar escribir`) → finaliza la escritura sin teclear `fin` y vuelve al Nivel 2 (`COMANDOS`).

---

## Micrófono Móvil y Multi-Micrófono automático

- Al arrancar ONDAS (si `[movil] activo = true` en `config.conf`), levanta un servidor HTTPS local en el puerto `8765` con certificado TLS autofirmado en `cert_movil/` (ignorado en Git).
- Abre en el navegador del móvil la dirección que aparece en el **Panel de Comandos** y en el clic derecho del icono (`https://<IP-de-tu-PC>:8765`), acepta el certificado local la primera vez y pulsa **`Micro ON`**.
- Usa **`AudioWorklet` a 16 kHz** en hilo dedicado y **`Wake Lock`** para que la pantalla no se apague.
- **Multi-micrófono automático:** puedes dejar activos el micro del PC y uno o varios teléfonos a la vez; ONDAS auto-calibra cada micrófono en dB (`suelo..techo`) y se balancea automáticamente hacia el que te oye más fuerte.
- Los perfiles individuales de cada micrófono (`[micro:<id>]`) se guardan en **`microfonos.local.conf`** (ignorado por Git para mantener tu privacidad).

---

## Panel de Comandos y controles en la bandeja

- **Sonido de arranque:** acorde ascendente al terminar de cargar los modelos y quedar listo en Nivel 1 (`ESCUCHAR`).
- **Clic izquierdo en el icono de ONDAS:** alterna entre Nivel 1 (`ESCUCHAR`) y Nivel 2 (`COMANDOS`).
- **Clic derecho en el icono de ONDAS:**
  - **`Panel de comandos...`**: ventana en vivo con el nivel activo (`ESCUCHAR > COMANDOS > ESCRIBIR`), micrófono activo, URL del móvil, último comando detectado, checkboxes/frases editables, comandos personalizados y guardado en caliente.
  - **`Reproducir / Parar portapapeles`** y **`Volumen reproduccion (20%–130% Boost)`**.
  - **`Micro movil (https://...)`**, `Activar / Desactivar Escuchar`, `Comandos voz`, `Auto-pegar al dictar`, `Modo rapido (texto limpio)`, `Escritura en directo`, `Filtros auto`, `Ignorar Silencio` y `Cerrar ONDAS`.

---

## Modo expresivo (opcional)

Desactivando `Modo rapido (texto limpio)` en el menú del micrófono, ONDAS analiza prosodia y eventos sonoros con **YAMNet (521 clases en español)**:

| Efecto en voz o entorno | Resultado en texto |
|---|---|
| Pausas cortas / largas | `Oye, escucha` / `Esto es normal...` |
| Pregunta / énfasis / susurro | `¿...?` / `¡...!` / `*susurra* (...)` |
| Alargamiento vocálico | `Hooola` / `Nooo` |
| Sonidos puntuales en su instante | `*tose* Hola *se rie*` |

---

## Instalación

```powershell
pip install -r requirements.txt
```

### Modelos locales necesarios (100% offline)

1. **FastConformer ES `int8` (STT principal, 100% solo español, ~125 MB):**
   - Descargar `config.json`, `vocab.txt` y `model.int8.onnx` de `OpenVoiceOS/stt_es_fastconformer_hybrid_large_pc_onnx` en `modelo_es/`.
2. **Vosk (español, detector de comandos en tiempo real):**
   - Colocar `vosk-model-small-es-0.42` en `modelo_vosk/` o `~/.cache/vosk/`.
3. **YAMNet ONNX (opcional, 521 sonidos en modo expresivo):**
   - Colocar `yamnet.onnx` en `modelo_sonidos/yamnet.onnx` (`modelo_sonidos/clases_es.csv` ya viene incluido).

---

## Uso, configuración y registros

Ejecutar sin ventana de consola:
```powershell
pythonw ONDAS.py
```

- **Configuración:** `config.conf` (comandos, motor STT, filtros, volumen, colores, puerto móvil y tope de log). Los perfiles por hardware/teléfono se guardan aparte en `microfonos.local.conf`.
- **Registros:** `REGISTROS/ondas_YYYYMMDD.log` registra toda la actividad del micrófono (`[OIDO-N1/N2/N3]`, `[COMANDO]`, `[DICTADO]`, `[ESCUCHAR]`, `[HABLAR]`) con rotación automática al llegar a `max_lineas_log` (`2000 → 1000` líneas).

## Licencia

MIT — ver `LICENSE`.
