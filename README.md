# ONDAS — Voz y sonidos locales en la bandeja de Windows

Aplicación **100% local (sin internet)** con dos iconos independientes en el área de notificación de Windows (API nativa Win32 vía `ctypes`):

- **HABLAR** (altavoz): lee en voz alta el texto del portapapeles con voz local de Windows (`SAPI`), modulando tono, velocidad y volumen según la puntuación/prosodia e ignorando emojis sin alterar el portapapeles.
- **ESCUCHAR** (micrófono): graba voz y sonidos del entorno, limpia zumbidos con filtros FFT automáticos, transcribe offline con **Vosk**, clasifica **521 eventos sonoros en español** con **YAMNet (ONNX)** y traduce la prosodia real palabra a palabra en texto expresivo estilo rol en el portapapeles.

## Controles en la bandeja

- **Clic izquierdo en HABLAR:** reproduce el portapapeles / vuelve a pulsar para parar al instante.
- **Clic izquierdo en ESCUCHAR:** empieza a grabar / vuelve a pulsar para parar, analizar y copiar al portapapeles.
- **Clic derecho en ambos:**
  - Activar o desactivar cada módulo de forma independiente.
  - Volumen del altavoz en caliente (`20%` a `130% Boost`) en **HABLAR**.
  - `Filtros auto` e `Ignorar Silencio` en **ESCUCHAR**.
  - `Cerrar Escuchar y Hablar` para salir limpiamente.

## Qué traduce al texto (ESCUCHAR)

| Efecto en voz o entorno | Resultado en texto |
|---|---|
| Pausas cortas / largas en su sitio exacto | `Oye, escucha` / `Esto es normal...` |
| Pregunta con subida tonal real | `¿Esto es una frase normal?` |
| Énfasis / grito / sorpresa | `¡Hola!` / `¡HOLA!` / `¡¿Qué?!` |
| Susurro | `*susurra* (hola...)` |
| Énfasis o bajada por palabra individual | `Oye, VEN aquí` / `Vale (creo...)` |
| Alargamiento vocálico real | `Hooola` / `Nooo` |
| Sonidos puntuales en su instante exacto | `*tose* Hola *se rie*` |
| Solo sonido (sin palabras) | `*tose fuerte*` / `*chasquea los dedos*` |

## Instalación

```powershell
pip install -r requirements.txt
```

### Modelos locales necesarios (100% offline)

1. **Vosk (español):** descargar `vosk-model-small-es-0.42` (o cualquier modelo español de Vosk) y colocarlo en `modelo_vosk/` o `~/.cache/vosk/`.
2. **YAMNet ONNX (521 sonidos):** descargar `yamnet.onnx` (de `mydubber-org/yamnet-onnx`) y colocarlo en `modelo_sonidos/yamnet.onnx`. El mapa completo de las 521 clases traducidas al español (`modelo_sonidos/clases_es.csv`) ya está incluido en el repositorio.

## Uso

Sin ventana de consola:
```powershell
pythonw ONDAS.py
```

Toda la configuración (sensibilidad, pausas, filtros, colores, volumen, ignorar emojis, cabecera de métricas) se edita en `config.conf`.

## Licencia

MIT — ver `LICENSE`.
