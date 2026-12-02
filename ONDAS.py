#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ONDAS.py — Dos iconos independientes en la bandeja del sistema de Windows:
  1. HABLAR   : Reproduce el texto del portapapeles con modulacion de tono, volumen y ritmo.
  2. ESCUCHAR : Graba voz, transcribe con Vosk y analiza tono, volumen, ritmo, timbre y expresion,
                copiando el resultado al portapapeles.

Clic izquierdo  : Iniciar / Parar la accion del icono pulsado.
Clic derecho    : Activar/Desactivar esa aplicacion independientemente, o cerrar ambas.
"""

import configparser
import csv
import ctypes
import ctypes.wintypes as wt
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from pathlib import Path

# Silenciar mensaje de bienvenida de pygame antes de importarlo
os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"

import numpy as np
import onnxruntime as ort
import pygame
import pyperclip
import sounddevice as sd
import vosk
from PIL import Image, ImageDraw
from scipy import signal

try:
    from faster_whisper import WhisperModel
except Exception:
    WhisperModel = None


# =============================================================================
# Lectura y guardado de config.conf
# =============================================================================

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.conf"
MODELO_VOSK_DIR = BASE_DIR / "modelo_vosk"
MODELO_WHISPER_DIR = BASE_DIR / "modelo_whisper"
MODELO_SONIDOS_DIR = BASE_DIR / "modelo_sonidos"
REGISTROS_DIR = BASE_DIR / "REGISTROS"
CACHE_VOSK_DIR = Path.home() / ".cache" / "vosk"
CACHE_HF_DIR = Path.home() / ".cache" / "huggingface" / "hub"


def _parsear_rgba(texto, defecto):
    try:
        partes = [int(x.strip()) for x in texto.split(",")]
        if len(partes) == 4:
            return tuple(partes)
    except Exception:
        pass
    return defecto


def _parsear_niveles(texto, cmd_base, tipo, sufijo):
    lista = []
    idx = 0
    for item in texto.split(","):
        item = item.strip()
        if not item:
            continue
        if ":" in item:
            val_txt, etq = item.split(":", 1)
            val = tipo(val_txt.strip())
            etq = etq.strip()
            texto_menu = f"{val}{sufijo} ({etq})"
        else:
            val = tipo(item)
            texto_menu = f"{val}{sufijo}"
        lista.append((cmd_base + idx, val, texto_menu))
        idx += 1
    return tuple(lista)


class ConfigOndas:
    def __init__(self, ruta=CONFIG_PATH):
        self.ruta = Path(ruta)
        self.parser = configparser.ConfigParser()
        self.cargar()

    def cargar(self):
        self.parser.read(self.ruta, encoding="utf-8")

        h = self.parser["hablar"] if "hablar" in self.parser else {}
        e = self.parser["escuchar"] if "escuchar" in self.parser else {}
        c = self.parser["colores"] if "colores" in self.parser else {}

        self.hablar_habilitado = self.parser.getboolean("hablar", "habilitado", fallback=True)
        self.voz = h.get("voz", "auto")
        self.volumen_pct = self.parser.getint("hablar", "volumen_pct", fallback=100)
        self.ignorar_emojis = self.parser.getboolean("hablar", "ignorar_emojis", fallback=True)
        self.ref_tono_hz = self.parser.getfloat("hablar", "ref_tono_hz", fallback=155.0)
        self.ref_volumen_db = self.parser.getfloat("hablar", "ref_volumen_db", fallback=-21.0)
        self.ref_ritmo_pal_s = self.parser.getfloat("hablar", "ref_ritmo_pal_s", fallback=3.0)
        self.niveles_volumen = _parsear_niveles(
            h.get("niveles_volumen", "20:Muy bajo, 40:Bajo, 60:Medio, 80:Alto, 100:Normal, 130:Boost"),
            2101, int, "%",
        )

        self.escuchar_habilitado = self.parser.getboolean("escuchar", "habilitado", fallback=True)
        self.motor_stt = e.get("motor_stt", "auto").strip().lower()
        self.frecuencia_muestreo = self.parser.getint("escuchar", "frecuencia_muestreo", fallback=16000)
        self.ganancia_auto_max = self.parser.getfloat("escuchar", "ganancia_auto_max", fallback=80.0)
        self.filtros_auto = self.parser.getboolean("escuchar", "filtros_auto", fallback=True)
        self.incluir_cabecera_voz = self.parser.getboolean("escuchar", "incluir_cabecera_voz", fallback=False)
        self.mostrar_duracion = self.parser.getboolean("escuchar", "mostrar_duracion", fallback=True)
        self.sensibilidad_texto = max(0.3, min(3.0, self.parser.getfloat("escuchar", "sensibilidad_texto", fallback=1.0)))
        self.pausa_corta_s = max(0.10, self.parser.getfloat("escuchar", "pausa_corta_s", fallback=0.30))
        self.pausa_larga_s = max(self.pausa_corta_s + 0.10, self.parser.getfloat("escuchar", "pausa_larga_s", fallback=0.65))
        self.reconocer_sonidos = self.parser.getboolean("escuchar", "reconocer_sonidos", fallback=True)
        self.ignorar_silencio = self.parser.getboolean("escuchar", "ignorar_silencio", fallback=True)
        self.max_sonidos = self.parser.getint("escuchar", "max_sonidos", fallback=2)
        self.umbral_sonido = self.parser.getfloat("escuchar", "umbral_sonido", fallback=0.12)
        self.f0_min_hz = self.parser.getfloat("escuchar", "f0_min_hz", fallback=75.0)
        self.f0_max_hz = self.parser.getfloat("escuchar", "f0_max_hz", fallback=450.0)
        self.ventana_ms = self.parser.getint("escuchar", "ventana_ms", fallback=40)
        self.paso_ms = self.parser.getint("escuchar", "paso_ms", fallback=20)

        blanco = (255, 255, 255, 255)
        gris_claro = (180, 185, 195, 255)
        oscuro = (30, 30, 30, 255)
        self.colores_hablar = {
            "listo": (_parsear_rgba(c.get("hablar_listo", ""), (34, 197, 94, 255)), blanco),
            "activo": (_parsear_rgba(c.get("hablar_activo", ""), (249, 115, 22, 255)), blanco),
            "desactivado": (_parsear_rgba(c.get("hablar_desactivado", ""), (75, 85, 99, 230)), gris_claro),
        }
        self.colores_escuchar = {
            "listo": (_parsear_rgba(c.get("escuchar_listo", ""), (14, 165, 233, 255)), blanco),
            "grabando": (_parsear_rgba(c.get("escuchar_grabando", ""), (239, 68, 68, 255)), blanco),
            "procesando": (_parsear_rgba(c.get("escuchar_procesando", ""), (234, 179, 8, 255)), oscuro),
            "desactivado": (_parsear_rgba(c.get("escuchar_desactivado", ""), (75, 85, 99, 230)), gris_claro),
        }

        self.guardar_log = self.parser.getboolean("registro", "guardar_log", fallback=True)

    def guardar_preferencias(
        self,
        hablar_habilitado,
        hablar_volumen,
        escuchar_habilitado,
        escuchar_ignorar_silencio=True,
        escuchar_filtros_auto=True,
    ):
        if "hablar" not in self.parser:
            self.parser["hablar"] = {}
        if "escuchar" not in self.parser:
            self.parser["escuchar"] = {}
        self.parser["hablar"]["habilitado"] = "true" if hablar_habilitado else "false"
        self.parser["hablar"]["volumen_pct"] = str(int(hablar_volumen))
        self.parser["escuchar"]["habilitado"] = "true" if escuchar_habilitado else "false"
        self.parser["escuchar"]["ignorar_silencio"] = "true" if escuchar_ignorar_silencio else "false"
        self.parser["escuchar"]["filtros_auto"] = "true" if escuchar_filtros_auto else "false"
        try:
            with open(self.ruta, "w", encoding="utf-8") as fh:
                self.parser.write(fh)
        except Exception:
            pass


CFG = ConfigOndas()

_LOCK_LOG = threading.Lock()


def registrar(categoria, mensaje):
    """Guarda cualquier evento, transcripcion, metrica o error en REGISTROS/ondas_YYYYMMDD.log."""
    if not CFG.guardar_log:
        return
    try:
        ahora = time.localtime()
        fecha_archivo = time.strftime("%Y%m%d", ahora)
        marca = time.strftime("%Y-%m-%d %H:%M:%S", ahora)
        REGISTROS_DIR.mkdir(parents=True, exist_ok=True)
        ruta_log = REGISTROS_DIR / f"ondas_{fecha_archivo}.log"
        texto_limpio = str(mensaje).replace("\r\n", " | ").replace("\n", " | ")
        linea = f"[{marca}] [{categoria}] {texto_limpio}\n"
        with _LOCK_LOG:
            with open(ruta_log, "a", encoding="utf-8") as fh:
                fh.write(linea)
    except Exception:
        pass


# =============================================================================
# Constantes Win32 para bandeja del sistema y menu contextual
# =============================================================================

FRECUENCIA_MUESTREO = CFG.frecuencia_muestreo
VOZ_TTS = CFG.voz
NIVELES_VOLUMEN = CFG.niveles_volumen

WM_DESTROY = 0x0002
WM_COMMAND = 0x0111
WM_APP = 0x8000
WM_ICONO_HABLAR = WM_APP + 1
WM_ICONO_ESCUCHAR = WM_APP + 2
WM_ACTUALIZAR_UI = WM_APP + 10

WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

NIIF_INFO = 0x00000001

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010

MF_STRING = 0x00000000
MF_CHECKED = 0x00000008
MF_POPUP = 0x00000010
MF_SEPARATOR = 0x00000800
TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002

ID_HABLAR = 1001
ID_ESCUCHAR = 1002

CMD_TOGGLE_HABLAR = 2001
CMD_TOGGLE_ESCUCHAR = 2002
CMD_TOGGLE_IGNORAR_SILENCIO = 2004
CMD_TOGGLE_FILTROS_AUTO = 2005
CMD_CERRAR_AMBOS = 2099


# =============================================================================
# Estructuras y firmas Win32 (64-bit / 32-bit seguras)
# =============================================================================

user32 = ctypes.windll.user32
shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", wt.HANDLE),
        ("hbrBackground", wt.HBRUSH),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wt.DWORD),
        ("Data2", wt.WORD),
        ("Data3", wt.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256),
        ("uVersion", wt.UINT),
        ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wt.HICON),
    ]


user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.RegisterClassW.restype = wt.ATOM
user32.CreateWindowExW.argtypes = [
    wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID,
]
user32.CreateWindowExW.restype = wt.HWND
user32.DestroyWindow.argtypes = [wt.HWND]
user32.DestroyWindow.restype = wt.BOOL
user32.DestroyIcon.argtypes = [wt.HICON]
user32.DestroyIcon.restype = wt.BOOL
user32.LoadImageW.argtypes = [wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT]
user32.LoadImageW.restype = wt.HANDLE
user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
user32.PostMessageW.restype = wt.BOOL
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.PostQuitMessage.restype = None
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_size_t, wt.LPCWSTR]
user32.AppendMenuW.restype = wt.BOOL
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.HWND, wt.LPVOID]
user32.TrackPopupMenu.restype = wt.BOOL
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.DestroyMenu.restype = wt.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
user32.GetCursorPos.restype = wt.BOOL
user32.SetForegroundWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.restype = wt.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(wt.MSG), wt.HWND, wt.UINT, wt.UINT]
user32.GetMessageW.restype = wt.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(wt.MSG)]
user32.TranslateMessage.restype = wt.BOOL
user32.DispatchMessageW.argtypes = [ctypes.POINTER(wt.MSG)]
user32.DispatchMessageW.restype = LRESULT
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE


# =============================================================================
# Generador de iconos con estados visuales
# =============================================================================

class GestorIconos:
    """Genera y mantiene los HICON de Windows para cada estado de Hablar y Escuchar."""

    def __init__(self):
        self._dir_tmp = tempfile.mkdtemp(prefix="ondas_iconos_")
        self._hicons = {}
        self._rutas = []
        self._crear_todos()

    def _dibujar_hablar(self, estado):
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        fondo, trazo = CFG.colores_hablar[estado]

        # Fondo circular con borde sutil
        d.ellipse((3, 3, 60, 60), fill=fondo, outline=(255, 255, 255, 70), width=2)

        # Cuerpo del altavoz
        d.rectangle((14, 25, 23, 39), fill=trazo)
        d.polygon([(23, 25), (34, 15), (34, 49), (23, 39)], fill=trazo)

        # Ondas sonoras
        if estado != "desactivado":
            d.arc((31, 21, 45, 43), start=-55, end=55, fill=trazo, width=4)
            ancho_ext = 5 if estado == "activo" else 3
            d.arc((35, 13, 55, 51), start=-58, end=58, fill=trazo, width=ancho_ext)
        else:
            d.line((15, 49, 49, 15), fill=(239, 68, 68, 255), width=6)

        return img

    def _dibujar_escuchar(self, estado):
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)

        fondo, trazo = CFG.colores_escuchar[estado]

        d.ellipse((3, 3, 60, 60), fill=fondo, outline=(255, 255, 255, 70), width=2)

        # Capsula del microfono
        d.rounded_rectangle((24, 13, 40, 36), radius=8, fill=trazo)
        # Soporte en U
        d.arc((18, 20, 46, 44), start=0, end=180, fill=trazo, width=4)
        # Pie del microfono
        d.line((32, 44, 32, 51), fill=trazo, width=4)
        d.line((23, 51, 41, 51), fill=trazo, width=4)

        if estado == "grabando":
            # Punto indicador de grabacion activa
            d.ellipse((44, 10, 56, 22), fill=(255, 255, 255, 255))
        elif estado == "desactivado":
            d.line((15, 49, 49, 15), fill=(239, 68, 68, 255), width=6)

        return img

    def _guardar_y_cargar(self, clave, imagen):
        ruta = os.path.join(self._dir_tmp, f"{clave}.ico")
        imagen.save(ruta, format="ICO", sizes=[(32, 32), (16, 16)])
        self._rutas.append(ruta)
        hicon = user32.LoadImageW(None, ruta, IMAGE_ICON, 32, 32, LR_LOADFROMFILE)
        self._hicons[clave] = hicon

    def _crear_todos(self):
        for est in ("listo", "activo", "desactivado"):
            self._guardar_y_cargar(f"hablar_{est}", self._dibujar_hablar(est))
        for est in ("listo", "grabando", "procesando", "desactivado"):
            self._guardar_y_cargar(f"escuchar_{est}", self._dibujar_escuchar(est))

    def obtener(self, clave):
        return self._hicons[clave]

    def limpiar(self):
        for hicon in self._hicons.values():
            if hicon:
                user32.DestroyIcon(hicon)
        self._hicons.clear()
        for ruta in self._rutas:
            try:
                os.remove(ruta)
            except OSError:
                pass
        try:
            os.rmdir(self._dir_tmp)
        except OSError:
            pass


# =============================================================================
# Analizador acustico y prosodico de voz (tono, volumen, ritmo, timbre, expresion)
# =============================================================================

class AnalizadorVoz:
    """Extrae metricas acusticas reales de una grabacion mono en float32."""

    def __init__(self, sr=FRECUENCIA_MUESTREO):
        self.sr = sr

    def _estimar_f0_ventana(self, tramo):
        """Estima F0 (Hz) por autocorrelacion normalizada en rango vocal 75-450 Hz."""
        energia = float(np.mean(tramo * tramo))
        if energia < 1e-6:
            return None

        tramo = tramo - np.mean(tramo)
        ventana = tramo * np.hanning(len(tramo))
        corr = np.correlate(ventana, ventana, mode="full")[len(ventana) - 1:]
        if corr[0] <= 1e-9:
            return None
        corr = corr / corr[0]

        lag_min = max(1, int(self.sr / CFG.f0_max_hz))
        lag_max = min(len(corr) - 1, int(self.sr / CFG.f0_min_hz))
        if lag_max <= lag_min:
            return None

        segmento = corr[lag_min:lag_max + 1]
        idx_pico = int(np.argmax(segmento))
        pico = float(segmento[idx_pico])

        # Umbral de periodicidad para distinguir voz sonora de ruido/fricativas
        if pico < 0.35:
            return None

        lag = lag_min + idx_pico
        return self.sr / float(lag)

    def analizar(self, audio_f32, texto=""):
        if audio_f32 is None or len(audio_f32) < int(self.sr * 0.1):
            return None

        audio = np.asarray(audio_f32, dtype=np.float32).flatten()
        duracion_total = len(audio) / float(self.sr)

        # Ventaneo configurable (por defecto 40 ms con paso de 20 ms)
        tam_v = int(self.sr * (CFG.ventana_ms / 1000.0))
        paso = int(self.sr * (CFG.paso_ms / 1000.0))
        n_ventanas = max(1, (len(audio) - tam_v) // paso + 1)

        rms_list = []
        f0_list = []
        centroides = []
        zcr_list = []
        ratio_alta_list = []

        freqs = np.fft.rfftfreq(tam_v, d=1.0 / self.sr)
        ventana_hann = np.hanning(tam_v)

        for i in range(n_ventanas):
            ini = i * paso
            tramo = audio[ini:ini + tam_v]
            if len(tramo) < tam_v:
                break
            rms = float(np.sqrt(np.mean(tramo * tramo) + 1e-12))
            rms_list.append(rms)

        rms_arr = np.array(rms_list, dtype=np.float32)
        if len(rms_arr) == 0:
            return None

        # Deteccion dinamica de actividad vocal (VAD)
        ruido_base = float(np.percentile(rms_arr, 15))
        pico_rms = float(np.max(rms_arr))
        umbral_voz = max(0.008, ruido_base * 2.2, pico_rms * 0.12)
        mascara_voz = rms_arr >= umbral_voz

        if not np.any(mascara_voz):
            mascara_voz = rms_arr >= (pico_rms * 0.5)

        # Recorrer solo ventanas con voz activa para F0, timbre y tension
        indices_voz = np.where(mascara_voz)[0]
        for idx in indices_voz:
            ini = int(idx) * paso
            tramo = audio[ini:ini + tam_v]
            f0 = self._estimar_f0_ventana(tramo)
            if f0 is not None:
                f0_list.append(f0)

            # ZCR (cruces por cero)
            zcr = float(np.mean(np.abs(np.diff(np.signbit(tramo)))))
            zcr_list.append(zcr)

            # Espectro (brillo y tension en altas frecuencias)
            esp = np.abs(np.fft.rfft(tramo * ventana_hann))
            suma_esp = float(np.sum(esp) + 1e-9)
            centroide = float(np.sum(freqs * esp) / suma_esp)
            centroides.append(centroide)

            energia_baja = float(np.sum(esp[freqs < 1000.0]) + 1e-9)
            energia_alta = float(np.sum(esp[freqs >= 2000.0]))
            ratio_alta_list.append(energia_alta / energia_baja)

        # --- Volumen y dinamica ---
        rms_voz = rms_arr[mascara_voz]
        rms_medio = float(np.mean(rms_voz))
        vol_db = 20.0 * math.log10(max(rms_medio, 1e-6))
        pico_db = 20.0 * math.log10(max(float(np.max(np.abs(audio))), 1e-6))
        p90 = 20.0 * math.log10(max(float(np.percentile(rms_voz, 90)), 1e-6))
        p10 = 20.0 * math.log10(max(float(np.percentile(rms_voz, 10)), 1e-6))
        dinamica_db = max(0.0, p90 - p10)

        if vol_db < -34:
            nivel_vol = "susurro"
        elif vol_db < -26:
            nivel_vol = "suave"
        elif vol_db < -17:
            nivel_vol = "normal"
        elif vol_db < -10:
            nivel_vol = "alto"
        else:
            nivel_vol = "muy_alto"

        # Shimmer aproximado (variacion de amplitud ventana a ventana)
        if len(rms_voz) > 2:
            shimmer = float(np.mean(np.abs(np.diff(rms_voz))) / (rms_medio + 1e-6))
        else:
            shimmer = 0.0

        # --- Tono (F0), rango y contorno ---
        if len(f0_list) >= 3:
            f0_arr = np.array(f0_list, dtype=np.float32)
            # Filtrar outliers extremos (octavas espurias)
            mediana = float(np.median(f0_arr))
            f0_limpio = f0_arr[(f0_arr >= mediana * 0.55) & (f0_arr <= mediana * 1.8)]
            if len(f0_limpio) < 2:
                f0_limpio = f0_arr

            tono_medio = float(np.median(f0_limpio))
            tono_min = float(np.percentile(f0_limpio, 10))
            tono_max = float(np.percentile(f0_limpio, 90))
            semitonos = 12.0 * math.log2(max(tono_max, 1.0) / max(tono_min, 1.0))

            if tono_medio < 130:
                registro = "grave"
            elif tono_medio < 200:
                registro = "medio"
            else:
                registro = "agudo"

            if semitonos < 2.2:
                expresividad = "monotono"
            elif semitonos < 5.0:
                expresividad = "moderado"
            elif semitonos < 9.0:
                expresividad = "expresivo"
            else:
                expresividad = "muy_expresivo"

            # Contorno final (ultimo 25% vs resto)
            corte = max(1, int(len(f0_limpio) * 0.75))
            base_f0 = float(np.median(f0_limpio[:corte]))
            fin_f0 = float(np.median(f0_limpio[corte:]))
            diff_st = 12.0 * math.log2(max(fin_f0, 1.0) / max(base_f0, 1.0))
            if diff_st >= 3.8:
                contorno = "ascendente"
            elif diff_st <= -2.5:
                contorno = "descendente"
            else:
                contorno = "plano"

            jitter = float(np.mean(np.abs(np.diff(f0_limpio))) / (tono_medio + 1e-6))
        else:
            tono_medio = 0.0
            tono_min = 0.0
            tono_max = 0.0
            semitonos = 0.0
            registro = "indeterminado"
            expresividad = "plano"
            contorno = "plano"
            jitter = 0.0

        # --- Ritmo y pausas ---
        tiempo_voz = max(0.1, float(np.sum(mascara_voz)) * 0.02)
        pausas = 0
        en_pausa = False
        largo_pausa = 0
        primera_voz = int(indices_voz[0]) if len(indices_voz) else 0
        ultima_voz = int(indices_voz[-1]) if len(indices_voz) else 0
        for flag in mascara_voz[primera_voz:ultima_voz + 1]:
            if not flag:
                largo_pausa += 1
                if not en_pausa and largo_pausa >= 11:  # >= 220 ms
                    pausas += 1
                    en_pausa = True
            else:
                largo_pausa = 0
                en_pausa = False

        palabras = len(texto.split()) if texto.strip() else 0
        pal_s = palabras / tiempo_voz if palabras > 0 else 0.0
        if pal_s == 0:
            nivel_ritmo = "sin_texto"
        elif pal_s < 1.8:
            nivel_ritmo = "lento"
        elif pal_s < 2.5:
            nivel_ritmo = "pausado"
        elif pal_s < 3.6:
            nivel_ritmo = "normal"
        elif pal_s < 4.6:
            nivel_ritmo = "rapido"
        else:
            nivel_ritmo = "acelerado"

        # --- Timbre y calidad vocal ---
        brillo_hz = float(np.mean(centroides)) if centroides else 0.0
        if brillo_hz < 1100:
            timbre = "calido"
        elif brillo_hz < 1900:
            timbre = "equilibrado"
        else:
            timbre = "brillante"

        ratio_alta = float(np.mean(ratio_alta_list)) if ratio_alta_list else 0.0
        zcr_medio = float(np.mean(zcr_list)) if zcr_list else 0.0
        if nivel_vol == "susurro" or (zcr_medio > 0.16 and vol_db < -28):
            calidad = "aireada"
        elif jitter > 0.14 or shimmer > 0.38:
            calidad = "vibrante"
        elif ratio_alta > 0.55 and vol_db > -18:
            calidad = "tensa"
        else:
            calidad = "firme"

        # --- Expresion / Intencion inferida ---
        if nivel_vol == "susurro":
            expresion = "susurro"
        elif contorno == "ascendente":
            expresion = "pregunta"
        elif nivel_vol in ("alto", "muy_alto") and (expresividad in ("expresivo", "muy_expresivo") or calidad == "tensa"):
            expresion = "enfasis"
        elif nivel_ritmo in ("rapido", "acelerado") and expresividad in ("expresivo", "muy_expresivo"):
            expresion = "entusiasmo"
        elif nivel_ritmo in ("lento", "pausado") and nivel_vol in ("suave", "normal"):
            expresion = "calma"
        else:
            expresion = "neutral"

        return {
            "duracion_s": round(duracion_total, 2),
            "tono_hz": round(tono_medio),
            "tono_min_hz": round(tono_min),
            "tono_max_hz": round(tono_max),
            "semitonos": round(semitonos, 1),
            "registro": registro,
            "expresividad": expresividad,
            "contorno": contorno,
            "volumen_db": round(vol_db, 1),
            "pico_db": round(pico_db, 1),
            "dinamica_db": round(dinamica_db, 1),
            "nivel_volumen": nivel_vol,
            "pal_s": round(pal_s, 1),
            "nivel_ritmo": nivel_ritmo,
            "pausas": pausas,
            "brillo_hz": round(brillo_hz),
            "timbre": timbre,
            "calidad": calidad,
            "expresion": expresion,
        }

    def _accion_rol_sonido(self, nombre, datos=None):
        if not ACCIONES_ROL:
            _cargar_mapa_clases_es()
        base = ACCIONES_ROL.get(nombre)
        if not base:
            base = f"sonido de {nombre.lower().replace('_', ' ')}"

        if not datos:
            return f"*{base}*"

        vol = datos.get("nivel_volumen", "normal")
        reg = datos.get("registro", "medio")
        matiz = ""
        if vol in ("alto", "muy_alto"):
            matiz = " fuerte"
        elif vol in ("susurro", "suave"):
            matiz = " suave"

        if nombre in ("Silbido", "Pitido", "Tono_puro") and reg in ("agudo", "grave"):
            matiz = f" {reg}{matiz}"

        return f"*{base}{matiz}*"

    def _alargar_palabra(self, palabra, dur_s, sens):
        """Alarga la vocal principal si la palabra fue estirada notablemente en el tiempo."""
        if len(palabra) < 2:
            return palabra
        umbral_dur = max(0.48, len(palabra) * 0.135) / sens
        if dur_s < umbral_dur:
            return palabra

        ratio = dur_s / max(umbral_dur, 0.05)
        extras = 2 if ratio < 1.5 else 3
        vocales = "aeiouáéíóúüAEIOUÁÉÍÓÚÜ"
        # Buscar la vocal mas natural para alargar (tildada, o ultima/penultima vocal)
        idx_obj = -1
        for i, ch in enumerate(palabra):
            if ch in "áéíóúÁÉÍÓÚ":
                idx_obj = i
                break
        if idx_obj == -1:
            pos_v = [i for i, ch in enumerate(palabra) if ch in vocales]
            if not pos_v:
                return palabra
            idx_obj = pos_v[-1] if len(pos_v) == 1 or len(palabra) <= 3 else pos_v[-2]

        return palabra[:idx_obj] + (palabra[idx_obj] * (1 + extras)) + palabra[idx_obj + 1:]

    def _medir_tramo(self, audio, t_ini, t_fin):
        """Mide volumen RMS (dB), pico (dB) y contorno tonal (semitonos) en [t_ini, t_fin]."""
        if audio is None or len(audio) == 0:
            return -60.0, -60.0, 0.0
        i0 = max(0, int(t_ini * self.sr))
        i1 = min(len(audio), int(t_fin * self.sr))
        if i1 - i0 < 64:
            return -60.0, -60.0, 0.0

        tramo = audio[i0:i1]
        rms = float(np.sqrt(np.mean(tramo * tramo) + 1e-12))
        vol_db = 20.0 * math.log10(max(rms, 1e-6))
        pico_db = 20.0 * math.log10(max(float(np.max(np.abs(tramo))), 1e-6))

        # Contorno tonal del tramo (ultimo 30% vs resto)
        tam_v = int(self.sr * (CFG.ventana_ms / 1000.0))
        paso = int(self.sr * (CFG.paso_ms / 1000.0))
        f0s = []
        for pos in range(0, len(tramo) - tam_v + 1, paso):
            f0 = self._estimar_f0_ventana(tramo[pos:pos + tam_v])
            if f0 is not None:
                f0s.append(f0)

        diff_st = 0.0
        if len(f0s) >= 6:
            arr = np.array(f0s, dtype=np.float32)
            med = float(np.median(arr))
            arr = arr[(arr >= med * 0.65) & (arr <= med * 1.55)]
            if len(arr) >= 6:
                corte = max(2, int(len(arr) * 0.72))
                base_f0 = float(np.median(arr[:corte]))
                fin_f0 = float(np.median(arr[corte:]))
                diff_st = 12.0 * math.log2(max(fin_f0, 1.0) / max(base_f0, 1.0))

        return vol_db, pico_db, diff_st

    def _puntuar_clausula(self, texto_clausula, vol_db, pico_db, diff_st, vol_global, calidad, es_susurro, tiene_pausa_larga, sens):
        txt = texto_clausula.strip()
        if not txt:
            return ""
        # Capitalizar primera letra sin pisar palabras ya en MAYUSCULAS por enfasis
        if txt[0].islower():
            txt = txt[0].upper() + txt[1:]

        palabras_limpias = [
            re.sub(r"[^a-záéíóúüñ]", "", w.lower())
            for w in txt.split()
            if not (w.startswith("*") and w.endswith("*"))
        ]
        palabras_limpias = [w for w in palabras_limpias if w]
        primera_pal = palabras_limpias[0] if palabras_limpias else ""
        ultima_pal = palabras_limpias[-1] if palabras_limpias else ""

        palabras_colgadas = {
            "de", "del", "el", "la", "los", "las", "un", "una", "unos", "unas",
            "que", "y", "e", "o", "u", "pero", "porque", "a", "al", "en", "con",
            "para", "por", "como", "si", "su", "mi", "tu", "es", "son",
        }
        inicios_pregunta = {
            "que", "qué", "como", "cómo", "cuando", "cuándo", "donde", "dónde",
            "quien", "quién", "quienes", "quiénes", "cual", "cuál", "cuales", "cuáles",
            "cuanto", "cuánto", "cuanta", "cuánta", "cuantos", "cuántos", "acaso",
        }

        # Nunca marcar como pregunta si la frase quedo cortada en una palabra colgada ("... de")
        if ultima_pal in palabras_colgadas:
            es_pregunta = False
        else:
            empieza_interrogativa = primera_pal in inicios_pregunta
            if empieza_interrogativa and not tiene_pausa_larga:
                umbral_preg = 2.2 / sens
            elif tiene_pausa_larga:
                # A mitad de frase la entonacion suele subir ligeramente por pausa, no por pregunta
                umbral_preg = 5.2 / sens
            else:
                umbral_preg = 4.0 / sens
            es_pregunta = diff_st >= umbral_preg

        umbral_alto = -16.5 - (sens - 1.0) * 2.5
        es_fuerte = (vol_db >= umbral_alto) or (pico_db >= -2.0 and vol_db >= -20.0)
        es_muy_fuerte = vol_db >= -10.5

        if es_susurro or vol_db < -34.0:
            # Limpiar parentesis individuales internos para evitar ((palabra...)...)
            txt_sus = re.sub(r"\(([^()]+?)\.\.\.\)", r"\1", txt)
            res = f"*susurra* ({txt_sus.lower()}...)"
        elif es_pregunta and es_fuerte:
            res = f"¡¿{txt}?!"
        elif es_pregunta:
            res = f"¿{txt}?"
        elif es_muy_fuerte:
            res = f"¡{txt.upper()}!"
        elif es_fuerte:
            res = f"¡{txt}!"
        elif tiene_pausa_larga or vol_db < -27.5 or ultima_pal in palabras_colgadas:
            res = f"{txt}..."
        else:
            res = txt

        if calidad == "vibrante" and not es_muy_fuerte and not es_susurro:
            res = f"*voz temblorosa* {res}"
        return res

    def _construir_texto_rol(self, texto, datos, sonidos, audio=None, palabras_ts=None, eventos_ts=None):
        texto_limpio = texto.strip()
        sonidos_lista = sonidos or []
        sens = CFG.sensibilidad_texto

        ruidos_fondo = {
            "Roce", "Rustle", "Ruido", "Ruido blanco", "Ruido rosa", "Ruido ambiental",
            "Zumbido", "Zumbido bajo", "Zumbido electrico", "Zumbido giratorio",
            "Viento", "Viento en micro", "Estatica", "Maquina de afeitar",
            "Ventilador", "Aire acondicionado", "Ambiente interior", "Ambiente de sala",
            "Grabacion ambiental", "Herramienta electrica",
            "Insecto", "Mosquito", "Mosca", "Abeja o avispa",
            "Motor", "Motor ligero", "Motor medio", "Motor pesado", "Motor al ralenti",
        }
        no_vocales = [(n, p) for n, p in sonidos_lista if n not in ("Voz", "Silencio")]

        # Caso 1: NO hay texto hablado -> etiquetas de rol en orden temporal
        if not texto_limpio and not palabras_ts:
            eventos_validos = [
                (t_s, n, p) for t_s, n, p in (eventos_ts or [])
                if n not in ("Voz", "Silencio")
            ]
            if eventos_validos:
                acciones = []
                for idx, (t_s, n, p) in enumerate(eventos_validos[:2]):
                    d_ev = datos if idx == 0 else None
                    acciones.append(self._accion_rol_sonido(n, d_ev))
                return " ".join(acciones)
            if no_vocales:
                acciones = [self._accion_rol_sonido(no_vocales[0][0], datos)]
                if len(no_vocales) > 1 and no_vocales[1][1] >= 35.0:
                    acciones.append(self._accion_rol_sonido(no_vocales[1][0], None))
                return " ".join(acciones)
            if any(n == "Voz" for n, _ in sonidos_lista):
                if datos and datos.get("nivel_volumen") in ("susurro", "suave"):
                    return "*murmura*"
                return "*habla*"
            if any(n == "Silencio" for n, _ in sonidos_lista):
                return "*silencio*"
            return ""

        # Caso 2: SI hay palabras con timestamps reales -> precision palabra a palabra y temporal
        if palabras_ts and audio is not None and len(audio) > 0:
            # 2.1 Medir cada palabra individualmente
            medidas = []
            for w in palabras_ts:
                t0 = float(w.get("start", 0.0))
                t1 = float(w.get("end", t0 + 0.1))
                pal = str(w.get("word", "")).strip()
                if not pal:
                    continue
                v_db, p_db, _ = self._medir_tramo(audio, t0, t1)
                medidas.append({
                    "word": pal,
                    "start": t0,
                    "end": t1,
                    "dur": max(0.05, t1 - t0),
                    "vol_db": v_db,
                    "pico_db": p_db,
                })

            if medidas:
                vols = [m["vol_db"] for m in medidas]
                vol_mediana = float(np.median(vols))
                umbral_enfasis_rel = 4.2 / sens
                umbral_baja_rel = 5.5 / sens

                # Eventos sonoros relevantes con timestamp (excluyendo voz y ruido de fondo)
                umbral_ev_voz = max(18.0, 28.0 / sens)
                eventos_voz = [
                    (t_s, n, p) for t_s, n, p in (eventos_ts or [])
                    if n not in ("Voz", "Silencio") and n not in ruidos_fondo and p >= umbral_ev_voz
                ]
                eventos_usados = set()

                def _eventos_en_rango(t_min, t_max):
                    hallados = []
                    for idx_e, (t_s, n, p) in enumerate(eventos_voz):
                        if idx_e in eventos_usados:
                            continue
                        if t_min <= t_s <= t_max:
                            eventos_usados.add(idx_e)
                            hallados.append(self._accion_rol_sonido(n, None))
                    return hallados

                # 2.2 Agrupar palabras en clausulas separadas por pausas largas
                clausulas = []
                actual = [medidas[0]]
                for prev, curr in zip(medidas, medidas[1:]):
                    gap = curr["start"] - prev["end"]
                    if gap >= CFG.pausa_larga_s:
                        clausulas.append((actual, True))
                        actual = [curr]
                    else:
                        actual.append(curr)
                clausulas.append((actual, False))

                partes_finales = []
                # Eventos ocurridos antes de la primera palabra
                partes_finales.extend(_eventos_en_rango(-1.0, medidas[0]["start"] + 0.15))

                calidad_global = datos.get("calidad", "firme") if datos else "firme"
                es_susurro_global = bool(datos and datos.get("nivel_volumen") == "susurro")
                uso_vibrante = False

                for idx_c, (grupo, pausa_despues) in enumerate(clausulas):
                    tokens = []
                    for i_w, m in enumerate(grupo):
                        pal = self._alargar_palabra(m["word"], m["dur"], sens)

                        # Enfasis o bajada de voz por palabra individual (solo si hay varias palabras)
                        if len(medidas) >= 2:
                            if (m["vol_db"] - vol_mediana) >= umbral_enfasis_rel and m["pico_db"] > -12.0:
                                pal = pal.upper()
                            elif (vol_mediana - m["vol_db"]) >= umbral_baja_rel and m["vol_db"] < -30.0:
                                pal = f"({pal.lower()}...)"

                        if i_w > 0:
                            gap_w = m["start"] - grupo[i_w - 1]["end"]
                            ev_medio = _eventos_en_rango(grupo[i_w - 1]["end"], m["start"] + 0.10)
                            if ev_medio:
                                tokens.extend(ev_medio)
                            elif gap_w >= CFG.pausa_corta_s and tokens:
                                tokens[-1] = tokens[-1] + ","

                        tokens.append(pal)

                    # Medir prosodia exacta de esta clausula
                    t_c0 = grupo[0]["start"]
                    t_c1 = grupo[-1]["end"]
                    v_c, p_c, st_c = self._medir_tramo(audio, t_c0, t_c1)
                    cal_c = calidad_global if (not uso_vibrante) else "firme"
                    if cal_c == "vibrante":
                        uso_vibrante = True

                    frase_c = self._puntuar_clausula(
                        " ".join(tokens),
                        v_c,
                        p_c,
                        st_c,
                        vol_mediana,
                        cal_c,
                        es_susurro_global and v_c < -30.0,
                        pausa_despues,
                        sens,
                    )
                    if frase_c:
                        partes_finales.append(frase_c)

                    # Eventos sonoros ocurridos durante la pausa entre clausulas
                    if idx_c + 1 < len(clausulas):
                        t_sig = clausulas[idx_c + 1][0][0]["start"]
                        partes_finales.extend(_eventos_en_rango(t_c1, t_sig + 0.10))

                # Eventos sonoros ocurridos al final (despues de la ultima palabra)
                partes_finales.extend(_eventos_en_rango(medidas[-1]["end"], 1e9))

                return " ".join(p for p in partes_finales if p).strip()

        # Fallback (si no hubo timestamps de palabras)
        primera = texto_limpio[0].upper() + texto_limpio[1:]
        resultado = primera
        if datos:
            vol = datos.get("nivel_volumen", "normal")
            exp = datos.get("expresion", "neutral")
            ritmo = datos.get("nivel_ritmo", "normal")
            pausas = datos.get("pausas", 0)
            if vol == "muy_alto":
                resultado = f"¡{primera.upper()}!"
            elif exp == "pregunta":
                resultado = f"¿{primera}?"
            elif exp == "susurro" or vol == "susurro":
                resultado = f"*susurra* ({texto_limpio.lower()}...)"
            elif exp == "enfasis" or vol == "alto":
                resultado = f"¡{primera.upper()}!" if datos.get("pico_db", -10.0) > -2.0 else f"¡{primera}!"
            elif exp == "entusiasmo" or ritmo == "acelerado":
                resultado = f"¡{primera}!"
            elif exp == "calma" or vol == "suave" or ritmo in ("lento", "pausado") or pausas >= 2:
                resultado = f"{primera}..."

        eventos_junto_voz = [(n, p) for n, p in no_vocales if p >= 30.0 and n not in ruidos_fondo]
        if eventos_junto_voz:
            resultado = f"{self._accion_rol_sonido(eventos_junto_voz[0][0], None)} {resultado}"
        return resultado

    def formatear_salida(self, texto, datos, sonidos=None, audio=None, palabras_ts=None, eventos_ts=None, duracion_s=None):
        lineas = []

        if CFG.incluir_cabecera_voz:
            if sonidos:
                partes_s = [f"{nombre}={pct:.1f}%" for nombre, pct in sonidos]
                lineas.append(f"[sonidos: {' | '.join(partes_s)}]")
            if datos:
                cabecera = (
                    f"[voz: tono={datos['tono_hz']}Hz({datos['registro']}, {datos['expresividad']}, contorno={datos['contorno']}) | "
                    f"volumen={datos['volumen_db']}dB({datos['nivel_volumen']}, pico={datos['pico_db']}dB, din={datos['dinamica_db']}dB) | "
                    f"ritmo={datos['pal_s']}pal/s({datos['nivel_ritmo']}, pausas={datos['pausas']}) | "
                    f"timbre={datos['timbre']}({datos['brillo_hz']}Hz) | "
                    f"calidad={datos['calidad']} | "
                    f"expresion={datos['expresion']}]"
                )
                lineas.append(cabecera)

        texto_rol = self._construir_texto_rol(
            texto, datos, sonidos, audio=audio, palabras_ts=palabras_ts, eventos_ts=eventos_ts
        )
        if texto_rol:
            if CFG.mostrar_duracion:
                dur = duracion_s if duracion_s is not None else (datos.get("duracion_s") if datos else None)
                if dur is not None and dur > 0:
                    texto_rol = f"{texto_rol} {max(1, int(round(dur)))}s"
            lineas.append(texto_rol)

        return "\n".join(lineas)


# =============================================================================
# Clasificador local de sonidos (YAMNet ONNX — 521 clases AudioSet en espanol)
# =============================================================================

ACCIONES_ROL = {}


def _cargar_mapa_clases_es():
    """Carga las 521 clases en espanol y sus etiquetas de rol desde modelo_sonidos/clases_es.csv."""
    clases = []
    ruta_es = MODELO_SONIDOS_DIR / "clases_es.csv"
    if ruta_es.is_file():
        with open(ruta_es, encoding="utf-8") as f:
            for fila in list(csv.reader(f))[1:]:
                if len(fila) >= 3:
                    nombre = fila[1].strip()
                    accion = fila[2].strip()
                    clases.append(nombre)
                    if nombre and accion and nombre not in ACCIONES_ROL:
                        ACCIONES_ROL[nombre] = accion
        return clases

    ruta_orig = MODELO_SONIDOS_DIR / "yamnet_class_map.csv"
    if ruta_orig.is_file():
        with open(ruta_orig, encoding="utf-8") as f:
            return [fila[2] for fila in list(csv.reader(f))[1:] if len(fila) >= 3]
    return []


class ClasificadorSonidos:
    """Detecta los sonidos principales (521 clases en espanol) usando YAMNet local en ONNX."""

    def __init__(self):
        self._sesion = None
        self._entrada = None
        self._clases = []
        self._lock = threading.Lock()

    def cargar(self):
        with self._lock:
            if self._sesion is not None:
                return True
            ruta_onnx = MODELO_SONIDOS_DIR / "yamnet.onnx"
            if not ruta_onnx.is_file():
                return False

            self._clases = _cargar_mapa_clases_es()
            if not self._clases:
                return False

            self._sesion = ort.InferenceSession(
                str(ruta_onnx),
                providers=["CPUExecutionProvider"],
            )
            self._entrada = self._sesion.get_inputs()[0].name
            return True

    def clasificar(self, audio_f32, ignorar_silencio=None):
        sonidos, _ = self.clasificar_temporal(audio_f32, ignorar_silencio=ignorar_silencio)
        return sonidos

    def clasificar_temporal(self, audio_f32, ignorar_silencio=None):
        """Devuelve (sonidos_globales, eventos_ts) con timestamp real de cada sonido."""
        if not CFG.reconocer_sonidos or audio_f32 is None or len(audio_f32) == 0:
            return [], []
        if not self.cargar():
            return [], []

        if ignorar_silencio is None:
            ignorar_silencio = CFG.ignorar_silencio

        onda = np.asarray(audio_f32, dtype=np.float32).flatten()
        # YAMNet requiere al menos 0.975 s (15600 muestras a 16 kHz)
        if len(onda) < 15600:
            onda = np.pad(onda, (0, 15600 - len(onda)), mode="constant")

        salida = self._sesion.run(None, {self._entrada: onda})
        scores = salida[0]
        if scores.ndim == 2 and scores.shape[0] > 0:
            # Combinar pico y media para no perder golpes/sonidos breves
            combinado = 0.6 * np.max(scores, axis=0) + 0.4 * np.mean(scores, axis=0)
        else:
            combinado = scores.flatten()
            scores = combinado.reshape(1, -1)

        indices = np.argsort(combinado)[::-1]
        resultados = []
        silencio_item = None
        vistos = set()
        for idx in indices:
            prob = float(combinado[idx])
            if prob < CFG.umbral_sonido:
                break
            if idx >= len(self._clases):
                continue
            nombre = self._clases[idx]
            if nombre in vistos:
                continue
            vistos.add(nombre)
            if ignorar_silencio and nombre in ("Silencio", "Silence"):
                silencio_item = (nombre, round(prob * 100.0, 1))
                continue
            resultados.append((nombre, round(prob * 100.0, 1)))
            if len(resultados) >= CFG.max_sonidos:
                break

        if not resultados and silencio_item is not None:
            resultados.append(silencio_item)

        # Calcular suelo de ruido por frames para distinguir ventilador constante de eventos reales
        n_frames = scores.shape[0]
        paso_m = int(0.48 * FRECUENCIA_MUESTREO)
        tam_m = int(0.975 * FRECUENCIA_MUESTREO)
        rms_frames = []
        for idx_f in range(n_frames):
            ini_f = idx_f * paso_m
            trozo_f = onda[ini_f:ini_f + tam_m]
            if len(trozo_f) > 0:
                rms_frames.append(float(np.sqrt(np.mean(trozo_f * trozo_f) + 1e-12)))
            else:
                rms_frames.append(0.0)
        suelo_ruido = float(np.percentile(rms_frames, 15)) if rms_frames else 0.0

        # Extraer linea temporal de eventos sonoros no vocales por frame (paso 0.48 s)
        eventos_brutos = []
        conteo_por_nombre = {}
        umbral_frame = max(0.18, CFG.umbral_sonido * 1.6)
        for idx_f in range(n_frames):
            t_centro = idx_f * 0.48 + 0.4875
            # Ignorar frames que son solo ruido de fondo plano (ventilador en pausas)
            if n_frames >= 3 and rms_frames[idx_f] < suelo_ruido * 1.45:
                continue
            fila = scores[idx_f]
            top_f = np.argsort(fila)[::-1][:4]
            for idx_c in top_f:
                prob = float(fila[idx_c])
                if prob < umbral_frame:
                    break
                if idx_c >= len(self._clases):
                    continue
                nombre = self._clases[idx_c]
                if nombre in ("Voz", "Silencio", "Speech", "Silence"):
                    continue
                eventos_brutos.append((t_centro, nombre, round(prob * 100.0, 1)))
                conteo_por_nombre[nombre] = conteo_por_nombre.get(nombre, 0) + 1
                break  # 1 evento dominante por frame

        # Descartar sonidos estacionarios (aparecen en >= 55% de una grabacion larga)
        estacionarios = {
            nom for nom, cnt in conteo_por_nombre.items()
            if n_frames >= 4 and (cnt / float(n_frames)) >= 0.55
        }

        # Agrupar eventos consecutivos iguales para no duplicar la misma accion
        eventos_ts = []
        for t_s, nombre, pct in eventos_brutos:
            if nombre in estacionarios:
                continue
            if eventos_ts and eventos_ts[-1][1] == nombre and (t_s - eventos_ts[-1][0]) <= 2.0:
                if pct > eventos_ts[-1][2]:
                    eventos_ts[-1] = (t_s, nombre, pct)
            else:
                eventos_ts.append((t_s, nombre, pct))

        return resultados, eventos_ts


# =============================================================================
# Filtros automaticos por analisis espectral FFT (paso-alto, notch, paso-bajo)
# =============================================================================

def aplicar_filtros_auto(audio_f32, sr):
    """Analiza la FFT del clip y aplica automaticamente solo los filtros necesarios."""
    if audio_f32 is None or len(audio_f32) < 64:
        return audio_f32

    x = np.asarray(audio_f32, dtype=np.float64).flatten()
    x = x - np.mean(x)
    nyq = (sr / 2.0) - 1.0

    esp = np.abs(np.fft.rfft(x * np.hanning(len(x)))) ** 2
    freqs = np.fft.rfftfreq(len(x), d=1.0 / sr)

    e_graves = float(np.sum(esp[freqs < 80.0]))
    e_voz = float(np.sum(esp[(freqs >= 80.0) & (freqs <= 4000.0)]) + 1e-12)
    e_siseo = float(np.sum(esp[freqs > 6500.0]))

    # 1. Paso-alto automatico (> 80 Hz) si hay exceso de graves/zumbido bajo
    if e_graves > e_voz * 0.12:
        sos = signal.butter(4, 80.0, btype="highpass", fs=sr, output="sos")
        x = signal.sosfiltfilt(sos, x)

    # 2. Notch automatico (caza-zumbidos 48-62 Hz y 96-124 Hz) si hay pico estrecho fijo
    esp2 = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    for f_ini, f_fin in ((48.0, 62.0), (96.0, 124.0)):
        mask = (freqs >= f_ini) & (freqs <= f_fin)
        if not np.any(mask):
            continue
        idxs = np.where(mask)[0]
        idx_pico = int(idxs[int(np.argmax(esp2[idxs]))])
        f_pico = float(freqs[idx_pico])
        val_pico = float(esp2[idx_pico])

        vecinos = esp2[((freqs >= f_pico - 15.0) & (freqs <= f_pico - 3.0)) |
                       ((freqs >= f_pico + 3.0) & (freqs <= f_pico + 15.0))]
        if len(vecinos) > 0:
            mediana = float(np.median(vecinos)) + 1e-12
            if val_pico > mediana * 6.0 and 10.0 < f_pico < nyq:
                b, a = signal.iirnotch(f_pico, 25.0, fs=sr)
                x = signal.filtfilt(b, a, x)

    # 3. Paso-bajo automatico (< 6500 Hz) solo si hay siseo agudo extremo
    if e_siseo > e_voz * 0.30 and 6500.0 < nyq:
        sos = signal.butter(4, 6500.0, btype="lowpass", fs=sr, output="sos")
        x = signal.sosfiltfilt(sos, x)

    return x.astype(np.float32)


# =============================================================================
# Motor ESCUCHAR (microfono + Vosk + AnalizadorVoz)
# =============================================================================

class MotorEscuchar:
    """Graba del microfono hasta recibir parada, transcribe y analiza la voz."""

    def __init__(self, al_cambiar_estado):
        self.al_cambiar_estado = al_cambiar_estado
        self.habilitado = CFG.escuchar_habilitado
        self.grabando = False
        self.procesando = False
        self.ignorar_silencio = CFG.ignorar_silencio
        self.filtros_auto = CFG.filtros_auto
        self._stream = None
        self._bloques = []
        self._modelo = None
        self._modelo_whisper = None
        self._lock = threading.Lock()
        self._lock_modelo = threading.Lock()
        self._analizador = AnalizadorVoz(FRECUENCIA_MUESTREO)
        self._sonidos = ClasificadorSonidos()
        vosk.SetLogLevel(-1)

    def alternar_ignorar_silencio(self):
        with self._lock:
            self.ignorar_silencio = not self.ignorar_silencio
        self.al_cambiar_estado()

    def alternar_filtros_auto(self):
        with self._lock:
            self.filtros_auto = not self.filtros_auto
        self.al_cambiar_estado()

    def precargar_modelo_async(self):
        threading.Thread(target=self._precargar_silencioso, daemon=True).start()

    def _precargar_silencioso(self):
        if CFG.motor_stt in ("auto", "whisper"):
            try:
                if self._buscar_modelo_whisper_local() is not None:
                    self._sonidos.cargar()
                    return
            except Exception:
                pass
        try:
            self._buscar_modelo_local()
        except Exception:
            pass
        try:
            self._sonidos.cargar()
        except Exception:
            pass

    def _buscar_modelo_whisper_local(self):
        if WhisperModel is None:
            return None
        with self._lock_modelo:
            if self._modelo_whisper is not None:
                return self._modelo_whisper

            candidatos = []
            if MODELO_WHISPER_DIR.is_dir():
                if (MODELO_WHISPER_DIR / "model.bin").is_file():
                    candidatos.append(MODELO_WHISPER_DIR)
                else:
                    for sub in sorted(MODELO_WHISPER_DIR.iterdir()):
                        if sub.is_dir() and (sub / "model.bin").is_file():
                            candidatos.append(sub)

            if not candidatos and CACHE_HF_DIR.is_dir():
                for repo in sorted(CACHE_HF_DIR.glob("models--Systran--faster-whisper-*")):
                    snaps = repo / "snapshots"
                    if snaps.is_dir():
                        for snap in sorted(snaps.iterdir()):
                            if snap.is_dir() and (snap / "model.bin").is_file():
                                candidatos.append(snap)

            if not candidatos:
                return None

            # CPU int8: 100% offline, rapido y sin tocar VRAM de la GPU
            self._modelo_whisper = WhisperModel(
                str(candidatos[0]),
                device="cpu",
                compute_type="int8",
                local_files_only=True,
            )
            registrar("SISTEMA", f"Modelo faster-whisper local cargado: {candidatos[0]}")
            return self._modelo_whisper

    def _transcribir_whisper(self, audio_f32):
        modelo = self._buscar_modelo_whisper_local()
        if modelo is None:
            return None, None
        segmentos, _ = modelo.transcribe(
            audio_f32,
            language="es",
            beam_size=3,
            word_timestamps=True,
            vad_filter=False,
        )
        trozos = []
        palabras_ts = []
        for seg in segmentos:
            t_seg = (seg.text or "").strip()
            if t_seg:
                trozos.append(t_seg)
            if seg.words:
                for w in seg.words:
                    pal = re.sub(r"^[¿¡\"'(\[]+|[.,;:!?\"')\]…]+$", "", (w.word or "").strip())
                    if pal:
                        palabras_ts.append({
                            "word": pal,
                            "start": float(w.start),
                            "end": float(w.end),
                        })
        return " ".join(trozos).strip(), palabras_ts

    def _transcribir_vosk(self, audio_i16):
        modelo = self._buscar_modelo_local()
        rec = vosk.KaldiRecognizer(modelo, FRECUENCIA_MUESTREO)
        rec.SetWords(True)

        tam_trozo = 8000
        trozos_texto = []
        palabras_ts = []
        for i in range(0, len(audio_i16), tam_trozo):
            if rec.AcceptWaveform(audio_i16[i:i + tam_trozo].tobytes()):
                res_p = json.loads(rec.Result())
                t_p = res_p.get("text", "").strip()
                if t_p:
                    trozos_texto.append(t_p)
                if res_p.get("result"):
                    palabras_ts.extend(res_p["result"])

        res = json.loads(rec.FinalResult())
        t_fin = res.get("text", "").strip()
        if t_fin:
            trozos_texto.append(t_fin)
        if res.get("result"):
            palabras_ts.extend(res["result"])

        return " ".join(trozos_texto).strip(), palabras_ts

    def _buscar_modelo_local(self):
        with self._lock_modelo:
            if self._modelo is not None:
                return self._modelo

            candidatos = []
            cache_vosk = str(CACHE_VOSK_DIR)
            local_vosk = str(MODELO_VOSK_DIR)

            for raiz in (local_vosk, cache_vosk):
                if os.path.isdir(raiz):
                    if os.path.isdir(os.path.join(raiz, "am")):
                        candidatos.append(raiz)
                    else:
                        for nombre in sorted(os.listdir(raiz)):
                            ruta = os.path.join(raiz, nombre)
                            if os.path.isdir(ruta) and "es" in nombre.lower() and os.path.isdir(os.path.join(ruta, "am")):
                                candidatos.append(ruta)

            if not candidatos:
                raise FileNotFoundError(
                    f"No se encontro modelo Vosk local en {local_vosk} ni en {cache_vosk}"
                )

            self._modelo = vosk.Model(candidatos[0])
            return self._modelo

    def estado_actual(self):
        if not self.habilitado:
            return "desactivado"
        if self.grabando:
            return "grabando"
        if self.procesando:
            return "procesando"
        return "listo"

    def tooltip_actual(self):
        est = self.estado_actual()
        mensajes = {
            "listo": "ESCUCHAR — Listo (clic: empezar a escuchar)",
            "grabando": "ESCUCHAR — Escuchando... (clic: parar y copiar)",
            "procesando": "ESCUCHAR — Analizando voz y transcribiendo...",
            "desactivado": "ESCUCHAR — Desactivado (clic derecho para activar)",
        }
        return mensajes[est]

    def _callback_audio(self, indata, frames, tiempo, status):
        if self.grabando:
            self._bloques.append(indata.copy())

    def toggle_clic(self):
        with self._lock:
            if not self.habilitado or self.procesando:
                return
            if not self.grabando:
                self._iniciar_grabacion()
            else:
                self._parar_y_procesar(descartar=False)

    def _iniciar_grabacion(self):
        self._bloques = []
        try:
            self._stream = sd.InputStream(
                samplerate=FRECUENCIA_MUESTREO,
                channels=1,
                dtype="float32",
                callback=self._callback_audio,
            )
            self.grabando = True
            self._stream.start()
            registrar("ESCUCHAR", "Inicio de grabacion")
        except Exception as e:
            self.grabando = False
            self._stream = None
            registrar("ERROR", f"Error al iniciar microfono: {e}")
        self.al_cambiar_estado()

    def _cerrar_stream(self):
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def _parar_y_procesar(self, descartar=False):
        self.grabando = False
        self._cerrar_stream()
        bloques = self._bloques
        self._bloques = []

        if descartar or not bloques:
            self.al_cambiar_estado()
            return

        self.procesando = True
        self.al_cambiar_estado()
        threading.Thread(target=self._hilo_procesar, args=(bloques,), daemon=True).start()

    def _hilo_procesar(self, bloques):
        try:
            audio_bruto = np.concatenate(bloques, axis=0).flatten()
            duracion_total = len(audio_bruto) / float(FRECUENCIA_MUESTREO)
            # Recortar los ultimos 0.18 s (clic del raton al parar la grabacion)
            if len(audio_bruto) > int(FRECUENCIA_MUESTREO * 0.65):
                audio_bruto = audio_bruto[:-int(FRECUENCIA_MUESTREO * 0.18)]

            if self.filtros_auto:
                audio_bruto = aplicar_filtros_auto(audio_bruto, FRECUENCIA_MUESTREO)

            # Ganancia automatica (Auto) segun el pico real del audio
            p99 = float(np.percentile(np.abs(audio_bruto), 99))
            if p99 > 5e-4:
                ganancia = min(CFG.ganancia_auto_max, max(1.0, 0.60 / p99))
            else:
                ganancia = 1.0

            # Amplificador de microfono con limitador suave (evita saturacion al escuchar lejos)
            if ganancia > 1.0:
                audio_vosk = np.tanh(audio_bruto * ganancia).astype(np.float32)
                audio_analisis = np.clip(audio_bruto * ganancia, -1.0, 1.0).astype(np.float32)
            else:
                audio_vosk = (audio_bruto * ganancia).astype(np.float32)
                audio_analisis = audio_vosk

            audio_i16 = np.clip(audio_vosk * 32767.0, -32768, 32767).astype(np.int16)

            motor_usado = "vosk"
            texto = ""
            palabras_ts = []
            if CFG.motor_stt in ("auto", "whisper"):
                texto_w, pals_w = self._transcribir_whisper(audio_vosk)
                if texto_w is not None:
                    motor_usado = "whisper"
                    texto = texto_w
                    palabras_ts = pals_w

            if motor_usado != "whisper":
                texto, palabras_ts = self._transcribir_vosk(audio_i16)

            datos_voz = self._analizador.analizar(audio_analisis, texto)
            sonidos, eventos_ts = self._sonidos.clasificar_temporal(
                audio_analisis, ignorar_silencio=self.ignorar_silencio
            )
            salida = self._analizador.formatear_salida(
                texto,
                datos_voz,
                sonidos,
                audio=audio_analisis,
                palabras_ts=palabras_ts,
                eventos_ts=eventos_ts,
                duracion_s=duracion_total,
            )

            resumen_voz = (
                f"tono={datos_voz['tono_hz']}Hz({datos_voz['registro']},{datos_voz['contorno']}) "
                f"vol={datos_voz['volumen_db']}dB(pico={datos_voz['pico_db']}dB,din={datos_voz['dinamica_db']}dB) "
                f"ritmo={datos_voz['pal_s']}pal/s calidad={datos_voz['calidad']} exp={datos_voz['expresion']}"
            ) if datos_voz else "sin_datos"
            registrar(
                "ESCUCHAR",
                f"stt={motor_usado} dur={duracion_total:.2f}s gan={ganancia:.1f}x filtros_auto={self.filtros_auto} | "
                f"texto_bruto='{texto}' | sonidos={sonidos} | eventos={eventos_ts} | "
                f"metricas=({resumen_voz}) | salida='{salida}'",
            )

            if salida and self.habilitado:
                pyperclip.copy(salida)
        except Exception as e:
            registrar("ERROR", f"Error al procesar audio en ESCUCHAR: {e}")
        finally:
            self.procesando = False
            self.al_cambiar_estado()

    def alternar_habilitado(self):
        with self._lock:
            self.habilitado = not self.habilitado
            if not self.habilitado and self.grabando:
                self._parar_y_procesar(descartar=True)
            else:
                self.al_cambiar_estado()

    def detener_todo(self):
        with self._lock:
            self.habilitado = False
            if self.grabando:
                self.grabando = False
                self._cerrar_stream()
                self._bloques = []


# =============================================================================
# Motor HABLAR (portapapeles -> modulacion prosodica -> edge-tts + pygame)
# =============================================================================

class MotorHablar:
    """Lee el portapapeles respetando tono, volumen y ritmo (por etiqueta o puntuacion)."""

    RE_CABECERA_SONIDOS = re.compile(r"^\[sonidos:[^\]]+\]\s*", re.IGNORECASE)
    RE_CABECERA_VOZ = re.compile(r"^\[voz:([^\]]+)\]\s*", re.IGNORECASE)
    RE_EMOJIS = re.compile(
        r"[0-9#*]\ufe0f?\u20e3"
        r"|[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U00002300-\U000023FF"
        r"\U00002B00-\U00002BFF\U0001F1E0-\U0001F1FF\u200d\ufe0e\ufe0f]+",
        flags=re.UNICODE,
    )

    def __init__(self, al_cambiar_estado):
        self.al_cambiar_estado = al_cambiar_estado
        self.habilitado = CFG.hablar_habilitado
        self.hablando = False
        self.volumen_pct = CFG.volumen_pct
        self._evento_parar = threading.Event()
        self._lock = threading.Lock()
        self._mixer_listo = False

    def establecer_volumen(self, pct):
        with self._lock:
            self.volumen_pct = int(pct)
            if self._mixer_listo:
                try:
                    pygame.mixer.music.set_volume(min(1.0, self.volumen_pct / 100.0))
                except Exception:
                    pass
        self.al_cambiar_estado()

    def _asegurar_mixer(self):
        if not self._mixer_listo:
            pygame.mixer.init()
            self._mixer_listo = True

    def estado_actual(self):
        if not self.habilitado:
            return "desactivado"
        if self.hablando:
            return "activo"
        return "listo"

    def tooltip_actual(self):
        est = self.estado_actual()
        v = f"{self.volumen_pct}%"
        mensajes = {
            "listo": f"HABLAR [{v}] — Listo (clic: leer portapapeles)",
            "activo": f"HABLAR [{v}] — Reproduciendo... (clic: parar)",
            "desactivado": f"HABLAR [{v}] — Desactivado (clic derecho para activar)",
        }
        return mensajes[est]

    def parsear_segmentos(self, texto_bruto):
        """Convierte el texto del portapapeles en lista de (texto, rate, pitch, volume)."""
        if not texto_bruto or not texto_bruto.strip():
            return []

        texto = texto_bruto.strip()
        base_rate = 0
        base_pitch = 0
        base_vol = 0

        # Ignorar cabecera [sonidos: ...] si viene del portapapeles de ESCUCHAR
        texto = self.RE_CABECERA_SONIDOS.sub("", texto).strip()

        # Si el texto trae metadatos [voz: ...] generados por ESCUCHAR, se usan para modular
        m = self.RE_CABECERA_VOZ.match(texto)
        if m:
            meta = m.group(1)
            texto = texto[m.end():].strip()

            m_tono = re.search(r"tono=(\d+)Hz", meta)
            if m_tono:
                hz = int(m_tono.group(1))
                if hz > 0:
                    base_pitch = max(-25, min(25, int((hz - CFG.ref_tono_hz) * 0.25)))

            m_vol = re.search(r"volumen=(-?\d+(?:\.\d+)?)dB", meta)
            if m_vol:
                db = float(m_vol.group(1))
                base_vol = max(-40, min(35, int((db - CFG.ref_volumen_db) * 3.0)))

            m_ritmo = re.search(r"ritmo=(\d+(?:\.\d+)?)pal/s", meta)
            if m_ritmo:
                ps = float(m_ritmo.group(1))
                if ps > 0:
                    base_rate = max(-30, min(35, int((ps - CFG.ref_ritmo_pal_s) * 18.0)))

        if not texto:
            return []

        # Ignorar emojis solo al leer (sin modificar el portapapeles)
        if CFG.ignorar_emojis:
            texto = self.RE_EMOJIS.sub(" ", texto)
            texto = re.sub(r"[ \t]{2,}", " ", texto).strip()
            if not texto:
                return []

        # Dividir por frases/saltos manteniendo signos para modular cada una
        partes = re.split(r"(?<=[.!?…\n])\s+", texto)
        segmentos = []
        for parte in partes:
            frase = parte.strip()
            if not frase:
                continue

            r, p, v = base_rate, base_pitch, base_vol

            # Detectar acotaciones de rol (*susurra*, *tose*, etc.) sin leer asteriscos
            es_susurro_rol = bool(re.search(r"\*[^*]*susurr[^*]*\*", frase, re.IGNORECASE))
            frase_limpia = re.sub(r"\*[^*]+\*\s*", "", frase).strip()
            if not frase_limpia:
                # Si solo era una acotacion (ej. "*tose fuerte*"), leerla suave sin asteriscos
                frase_limpia = frase.replace("*", "").strip()
                v -= 15
                r -= 8
            if not frase_limpia:
                continue

            if es_susurro_rol:
                v -= 24
                p -= 8
                r -= 14

            if ("!" in frase_limpia or "¡" in frase_limpia) and ("?" in frase_limpia or "¿" in frase_limpia):
                v += 20
                p += 12
                r += 5
            elif "!" in frase_limpia or "¡" in frase_limpia:
                v += 18
                p += 8
                r += 6
            elif "?" in frase_limpia or "¿" in frase_limpia:
                p += 10
                r += 2
            elif "..." in frase_limpia or "…" in frase_limpia or (frase_limpia.startswith("(") and frase_limpia.endswith(")")):
                v -= 18
                p -= 6
                r -= 12

            letras = [c for c in frase_limpia if c.isalpha()]
            if len(letras) >= 4 and all(c.isupper() for c in letras):
                v += 22
                p += 5
                r -= 5

            boost_extra = max(0, self.volumen_pct - 100)
            r = max(-45, min(50, r))
            p = max(-30, min(30, p))
            v = max(-50, min(80, v + boost_extra))

            segmentos.append((frase_limpia, r, p, v))

        return segmentos

    def toggle_clic(self):
        with self._lock:
            if not self.habilitado:
                return
            if self.hablando:
                self._solicitar_parada()
                return

            try:
                texto = pyperclip.paste()
            except Exception:
                texto = ""

            segmentos = self.parsear_segmentos(texto)
            if not segmentos:
                return

            self._evento_parar.clear()
            self.hablando = True
            self.al_cambiar_estado()
            registrar("HABLAR", f"Inicio reproduccion vol={self.volumen_pct}% segmentos={len(segmentos)} | texto='{texto.strip()}'")
            threading.Thread(target=self._hilo_hablar, args=(segmentos,), daemon=True).start()

    def _solicitar_parada(self):
        self._evento_parar.set()
        registrar("HABLAR", "Parada solicitada por usuario")
        if self._mixer_listo:
            try:
                pygame.mixer.music.stop()
            except Exception:
                pass

    def _generar_wav_sapi(self, frase, r, p, v, ruta_wav):
        # Traducir rate (-45..+50 %) a SAPI (-10..+10) y volumen (0..100)
        rate_sapi = max(-6, min(6, int(round(r / 10.0))))
        vol_sapi = max(20, min(100, int(100 + min(0, v))))

        env = os.environ.copy()
        env["ONDAS_WAV"] = ruta_wav
        env["ONDAS_TXT"] = frase
        env["ONDAS_RATE"] = str(rate_sapi)
        env["ONDAS_VOL"] = str(vol_sapi)
        env["ONDAS_VOZ"] = "" if VOZ_TTS.lower() == "auto" else VOZ_TTS

        ps = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "if ($env:ONDAS_VOZ) { try { $s.SelectVoice($env:ONDAS_VOZ) } catch {} } "
            "else { $v = $s.GetInstalledVoices() | Where-Object { $_.VoiceInfo.Culture.Name -like 'es*' } | Select-Object -First 1; "
            "if ($v) { $s.SelectVoice($v.VoiceInfo.Name) } }; "
            "$s.Rate = [int]$env:ONDAS_RATE; "
            "$s.Volume = [int]$env:ONDAS_VOL; "
            "$s.SetOutputToWaveFile($env:ONDAS_WAV); "
            "$s.Speak($env:ONDAS_TXT); "
            "$s.Dispose()"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            env=env,
            creationflags=0x08000000,
            capture_output=True,
        )
        if res.returncode != 0 or not os.path.exists(ruta_wav) or os.path.getsize(ruta_wav) < 44:
            raise RuntimeError("SAPI no pudo generar audio")

        # Aplicar modulacion real de tono (pitch) y boost (>100%) al WAV
        factor_pitch = 1.0 + (p / 220.0)
        factor_boost = 1.0 + (max(0, v) / 100.0)
        if abs(factor_pitch - 1.0) > 0.015 or factor_boost > 1.02:
            with wave.open(ruta_wav, "rb") as wr:
                nch = wr.getnchannels()
                sw = wr.getsampwidth()
                sr = wr.getframerate()
                frames = wr.readframes(wr.getnframes())
            if sw == 2 and frames:
                datos = np.frombuffer(frames, dtype=np.int16).astype(np.float32) / 32768.0
                if factor_boost > 1.02:
                    datos = np.tanh(datos * factor_boost)
                sr_nuevo = max(8000, min(48000, int(sr * factor_pitch)))
                salida_i16 = np.clip(datos * 32767.0, -32768, 32767).astype(np.int16)
                with wave.open(ruta_wav, "wb") as ww:
                    ww.setnchannels(nch)
                    ww.setsampwidth(2)
                    ww.setframerate(sr_nuevo)
                    ww.writeframes(salida_i16.tobytes())

    def _generar_audio_segmento(self, frase, r, p, v):
        fd, ruta_wav = tempfile.mkstemp(prefix="ondas_tts_", suffix=".wav")
        os.close(fd)
        self._generar_wav_sapi(frase, r, p, v, ruta_wav)
        return ruta_wav

    def _hilo_hablar(self, segmentos):
        ruta_tmp = None
        try:
            self._asegurar_mixer()
            for frase, r, p, v in segmentos:
                if self._evento_parar.is_set():
                    break

                ruta_tmp = self._generar_audio_segmento(frase, r, p, v)
                if self._evento_parar.is_set():
                    break

                pygame.mixer.music.load(ruta_tmp)
                pygame.mixer.music.set_volume(min(1.0, self.volumen_pct / 100.0))
                pygame.mixer.music.play()
                while pygame.mixer.music.get_busy():
                    if self._evento_parar.is_set():
                        pygame.mixer.music.stop()
                        break
                    time.sleep(0.04)

                try:
                    pygame.mixer.music.unload()
                except Exception:
                    pass
                try:
                    os.remove(ruta_tmp)
                except OSError:
                    pass
                ruta_tmp = None
            registrar("HABLAR", "Fin reproduccion" if not self._evento_parar.is_set() else "Reproduccion detenida")
        except Exception as e:
            registrar("ERROR", f"Error en HABLAR: {e}")
        finally:
            if ruta_tmp and os.path.exists(ruta_tmp):
                try:
                    os.remove(ruta_tmp)
                except OSError:
                    pass
            self.hablando = False
            self.al_cambiar_estado()

    def alternar_habilitado(self):
        with self._lock:
            self.habilitado = not self.habilitado
            if not self.habilitado and self.hablando:
                self._solicitar_parada()
            self.al_cambiar_estado()

    def detener_todo(self):
        with self._lock:
            self.habilitado = False
            self._solicitar_parada()
            if self._mixer_listo:
                try:
                    pygame.mixer.quit()
                except Exception:
                    pass
                self._mixer_listo = False


# =============================================================================
# Aplicacion de bandeja del sistema (2 iconos independientes)
# =============================================================================

class AppOndasTray:
    def __init__(self):
        self.iconos = GestorIconos()
        self.hwnd = None
        self.hablar = MotorHablar(self._notificar_actualizacion)
        self.escuchar = MotorEscuchar(self._notificar_actualizacion)
        self._wndproc = WNDPROC(self._procesar_mensaje)

    def _guardar_preferencias(self):
        CFG.guardar_preferencias(
            self.hablar.habilitado,
            self.hablar.volumen_pct,
            self.escuchar.habilitado,
            self.escuchar.ignorar_silencio,
            self.escuchar.filtros_auto,
        )

    def _notificar_actualizacion(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_ACTUALIZAR_UI, 0, 0)

    def _nid(self, uid, msg_cb, clave_icono, tooltip):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = uid
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = msg_cb
        nid.hIcon = self.iconos.obtener(clave_icono)
        nid.szTip = tooltip[:127]
        return nid

    def _agregar_iconos(self):
        nid_h = self._nid(
            ID_HABLAR, WM_ICONO_HABLAR,
            f"hablar_{self.hablar.estado_actual()}",
            self.hablar.tooltip_actual(),
        )
        nid_e = self._nid(
            ID_ESCUCHAR, WM_ICONO_ESCUCHAR,
            f"escuchar_{self.escuchar.estado_actual()}",
            self.escuchar.tooltip_actual(),
        )
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid_h))
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid_e))

    def _actualizar_iconos(self):
        nid_h = self._nid(
            ID_HABLAR, WM_ICONO_HABLAR,
            f"hablar_{self.hablar.estado_actual()}",
            self.hablar.tooltip_actual(),
        )
        nid_e = self._nid(
            ID_ESCUCHAR, WM_ICONO_ESCUCHAR,
            f"escuchar_{self.escuchar.estado_actual()}",
            self.escuchar.tooltip_actual(),
        )
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid_h))
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid_e))

    def _quitar_iconos(self):
        for uid in (ID_HABLAR, ID_ESCUCHAR):
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = uid
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _mostrar_menu(self, cual):
        menu = user32.CreatePopupMenu()
        if cual == "hablar":
            etiqueta = "Desactivar Hablar" if self.hablar.habilitado else "Activar Hablar"
            user32.AppendMenuW(menu, MF_STRING, CMD_TOGGLE_HABLAR, etiqueta)

            sub_vol = user32.CreatePopupMenu()
            for cmd_id, pct, texto_item in NIVELES_VOLUMEN:
                flags = MF_STRING | (MF_CHECKED if self.hablar.volumen_pct == pct else 0)
                user32.AppendMenuW(sub_vol, flags, cmd_id, texto_item)
            user32.AppendMenuW(menu, MF_POPUP, sub_vol, f"Volumen altavoz ({self.hablar.volumen_pct}%)")
        else:
            etiqueta = "Desactivar Escuchar" if self.escuchar.habilitado else "Activar Escuchar"
            user32.AppendMenuW(menu, MF_STRING, CMD_TOGGLE_ESCUCHAR, etiqueta)

            flags_fil = MF_STRING | (MF_CHECKED if self.escuchar.filtros_auto else 0)
            user32.AppendMenuW(menu, flags_fil, CMD_TOGGLE_FILTROS_AUTO, "Filtros auto")

            flags_sil = MF_STRING | (MF_CHECKED if self.escuchar.ignorar_silencio else 0)
            user32.AppendMenuW(menu, flags_sil, CMD_TOGGLE_IGNORAR_SILENCIO, "Ignorar Silencio")

        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, CMD_CERRAR_AMBOS, "Cerrar Escuchar y Hablar")

        pt = wt.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        user32.TrackPopupMenu(
            menu,
            TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON,
            pt.x,
            pt.y,
            0,
            self.hwnd,
            None,
        )
        user32.PostMessageW(self.hwnd, 0, 0, 0)
        user32.DestroyMenu(menu)

    def _procesar_mensaje(self, hwnd, msg, wparam, lparam):
        if msg == WM_ICONO_HABLAR:
            evento = lparam & 0xFFFF
            if evento == WM_LBUTTONUP:
                self.hablar.toggle_clic()
            elif evento == WM_RBUTTONUP:
                self._mostrar_menu("hablar")
            return 0

        if msg == WM_ICONO_ESCUCHAR:
            evento = lparam & 0xFFFF
            if evento == WM_LBUTTONUP:
                self.escuchar.toggle_clic()
            elif evento == WM_RBUTTONUP:
                self._mostrar_menu("escuchar")
            return 0

        if msg == WM_ACTUALIZAR_UI:
            self._actualizar_iconos()
            return 0

        if msg == WM_COMMAND:
            cmd = wparam & 0xFFFF
            if cmd == CMD_TOGGLE_HABLAR:
                self.hablar.alternar_habilitado()
                self._guardar_preferencias()
                registrar("CONFIG", f"HABLAR habilitado={self.hablar.habilitado}")
            elif cmd == CMD_TOGGLE_ESCUCHAR:
                self.escuchar.alternar_habilitado()
                self._guardar_preferencias()
                registrar("CONFIG", f"ESCUCHAR habilitado={self.escuchar.habilitado}")
            elif cmd == CMD_TOGGLE_IGNORAR_SILENCIO:
                self.escuchar.alternar_ignorar_silencio()
                self._guardar_preferencias()
                registrar("CONFIG", f"ignorar_silencio={self.escuchar.ignorar_silencio}")
            elif cmd == CMD_TOGGLE_FILTROS_AUTO:
                self.escuchar.alternar_filtros_auto()
                self._guardar_preferencias()
                registrar("CONFIG", f"filtros_auto={self.escuchar.filtros_auto}")
            elif cmd == CMD_CERRAR_AMBOS:
                self.cerrar()
            else:
                for cid, pct, _ in NIVELES_VOLUMEN:
                    if cmd == cid:
                        self.hablar.establecer_volumen(pct)
                        self._guardar_preferencias()
                        registrar("CONFIG", f"HABLAR volumen={pct}%")
                        return 0
            return 0

        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0

        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def cerrar(self):
        registrar("SISTEMA", "Cierre de ONDAS (Hablar y Escuchar)")
        self.hablar.detener_todo()
        self.escuchar.detener_todo()
        self._quitar_iconos()
        self.iconos.limpiar()
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = None

    def ejecutar(self):
        registrar(
            "SISTEMA",
            f"Inicio de ONDAS | hablar={self.hablar.habilitado}({self.hablar.volumen_pct}%) "
            f"escuchar={self.escuchar.habilitado} filtros_auto={self.escuchar.filtros_auto} "
            f"ignorar_silencio={self.escuchar.ignorar_silencio}",
        )
        hinst = kernel32.GetModuleHandleW(None)
        nombre_clase = "ONDAS_TRAY_CLASE"

        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinst
        wc.lpszClassName = nombre_clase
        user32.RegisterClassW(ctypes.byref(wc))

        self.hwnd = user32.CreateWindowExW(
            0, nombre_clase, "ONDAS", 0,
            0, 0, 0, 0,
            None, None, hinst, None,
        )
        self._agregar_iconos()
        self.escuchar.precargar_modelo_async()

        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


if __name__ == "__main__":
    app = AppOndasTray()
    app.ejecutar()
