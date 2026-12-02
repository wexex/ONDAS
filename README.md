# ONDAS v3 — Comandos de voz, escritura en directo y altavoz local en Windows

Aplicación **100% local (cero internet en ejecución)** con un único icono en la bandeja del sistema de Windows (API nativa Win32 vía `ctypes`), diseñada para funcionar en CPU (`int8`, **0 VRAM**) sin interferir con entrenamientos o juegos en GPU:

- **ESCUCHAR** (icono único en la bandeja): motor de comandos de voz por niveles (`ESCUCHAR > COMANDOS > ACCIONES`), **Panel de Comandos** editable en vivo, **Micrófono Móvil por navegador** (`https://<IP-PC>:8765`, 0 instalaciones en el teléfono), escritura en directo palabra a palabra en **100% español** (**NVIDIA FastConformer ES `int8`** vía `onnx-asr`), lectura en voz alta del portapapeles/selección por comando **`reproducir`** (voz local `SAPI` offline con volumen `20%–130% Boost`), borrado de la última palabra con **`borrar`**, escritura directa vía `SendInput` Unicode sin tocar el portapapeles y anti-eco automático.

---

## Niveles de comandos (`ESCUCHAR > COMANDOS > ACCIONES`)

ONDAS v3 separa la escucha en **3 niveles** para evitar activaciones accidentales:

1. **Nivel 1 — `ESCUCHAR` (icono azul):**
   - Solo atiende a la palabra de activación **`escuchar`** (o clic izquierdo en el icono).
   - Ignora cualquier acción (`escribir`, `copiar`, `pegar`, `enter`...) para no dispararse por error.
2. **Nivel 2 — `COMANDOS` (icono morado con punto verde):**
   - Escucha los comandos activos del **Panel de Comandos**:
     - **`escribir`** (`escribir`, `escribe`, `dictar`) → entra al Nivel 3 (`ESCRIBIR`).
     - **`copiar`** → `Ctrl+C`.
     - **`pegar`** → `Ctrl+V`.
     - **`enter`** (`enter`, `intro`, `enviar`) → pulsa `Enter`.
     - **`borrar`** (`borrar`, `borra`, `borrar palabra`, `deshacer`) → borra la última palabra (`Ctrl+Shift+Izquierda` + `Backspace`).
     - **`reproducir`** (`reproducir`, `lee`, `leer`, `hablar`) → lee en voz alta el texto seleccionado con el ratón (sin perder tu portapapeles; si no hay selección, lee el portapapeles).
     - **`para`** (`para`, `parar`, `calla`, `stop`, `detener`) → detiene al instante la reproducción de voz en curso.
     - **`cambiar ventana`** (`cambiar ventana`, `cambia ventana`, `otra ventana`, `siguiente ventana`) → alterna de ventana (`Alt+Tab`) y auto-enfoca la caja de texto editable mediante Windows UI Automation.
     - **`seleccionar <app>`** (`seleccionar`, `ventana`, `ir a`, `pon` + nombre de ventana abierta, ej. *`seleccionar claude`*, *`seleccionar youtube`*, *`seleccionar terminal`*, *`seleccionar antigravity`*) → busca dinámicamente entre las ventanas abiertas, la trae al frente y auto-enfoca su caja de texto.
     - **Comandos personalizados** (texto directo o atajos como `ctrl+z`, `tab`, `borrar`).
     - **`salir`** / **`cerrar micro`** (o clic izquierdo) → vuelve al Nivel 1 (`ESCUCHAR`).
3. **Nivel 3 — `ACCIÓN: ESCRIBIR` (icono rojo):**
   - Escribe en directo **palabra a palabra** donde esté el cursor (en español puro y minúsculas limpias, sin tocar el portapapeles ni pulsar `Enter`).
   - Di **`borrar eso`** o **`borrar esto`** en cualquier momento para borrar solo la última palabra en vivo sin salir de la escritura.
   - Di **`saltar línea`** (`salto de línea`, `nueva línea`, `punto y aparte`) para meter un salto de línea (`Shift+Enter`) sin enviar.
   - Di **`deletrear`** (`deletrea`, `letra por letra`) y luego las letras en español (ej. *"ge i te hache u be"* → `github`) para escribir palabras desconocidas o siglas.
   - Di **`seleccionar todo`** (`selecciona todo`, `marcar todo`) para enviar `Ctrl+A` sin salir de la escritura.
   - Di **`enviar`** (o **`enviar esto`**) en cualquier momento para pulsar `Enter` sin teclear la palabra y seguir escribiendo.
   - Al decir **`fin`** (`fin`, `terminar`, `parar escribir`) → finaliza la escritura sin teclear `fin` y vuelve al Nivel 2 (`COMANDOS`).

---

## Panel de Comandos y controles en la bandeja

- **Clic izquierdo en ESCUCHAR:** alterna entre Nivel 1 (`ESCUCHAR`) y Nivel 2 (`COMANDOS`).
- **Clic derecho en ESCUCHAR:**
  - **`Panel de comandos...`**: ventana en vivo con el nivel activo (`ESCUCHAR > COMANDOS > ESCRIBIR`), último comando detectado, checkboxes y frases editables de cada comando, alta/borrado de comandos personalizados y botón **Guardar y aplicar** en caliente.
  - `Activar / Desactivar Escuchar`, `Comandos voz`, `Auto-pegar al dictar`, `Modo rapido (texto limpio)`, `Escritura en directo`, `Filtros auto`, `Ignorar Silencio`.
- **Clic izquierdo en HABLAR:** lee el portapapeles / vuelve a pulsar para parar al instante (el micrófono se silencia automáticamente mientras el altavoz reproduce para evitar eco).
- **Clic derecho en HABLAR:** activar/desactivar y volumen (`20%` a `130% Boost`).
- **`Cerrar Escuchar y Hablar`:** cierre limpio de ambos módulos y del panel.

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

## Uso y configuración

Ejecutar sin ventana de consola:
```powershell
pythonw ONDAS.py
```

- Toda la configuración (comandos, niveles, motor STT, filtros, volumen, colores y registros) se guarda en `config.conf`.
- Los registros diarios de actividad, latencias y errores se guardan en `REGISTROS/ondas_YYYYMMDD.log`.

## Licencia

MIT — ver `LICENSE`.
