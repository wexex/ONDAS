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

import base64
import configparser
import csv
import ctypes
import ctypes.wintypes as wt
import hashlib
import json
import math
import os
import queue
import re
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
import wave
import winsound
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

try:
    import onnx_asr
except Exception:
    onnx_asr = None

try:
    from spellchecker import SpellChecker
except Exception:
    SpellChecker = None


# =============================================================================
# Lectura y guardado de config.conf
# =============================================================================

BASE_DIR = Path(__file__).resolve().parent
CONFIG_PATH = BASE_DIR / "config.conf"
MICROFONOS_LOCAL_PATH = BASE_DIR / "microfonos.local.conf"
MODELO_VOSK_DIR = BASE_DIR / "modelo_vosk"
MODELO_WHISPER_DIR = BASE_DIR / "modelo_whisper"
MODELO_WHISPER_BASE_DIR = BASE_DIR / "modelo_whisper_base"
MODELO_ES_DIR = BASE_DIR / "modelo_es"
MODELO_PARAKEET_DIR = BASE_DIR / "modelo_parakeet"
MODELO_SONIDOS_DIR = BASE_DIR / "modelo_sonidos"
CERT_MOVIL_DIR = BASE_DIR / "cert_movil"
REGISTROS_DIR = BASE_DIR / "REGISTROS"
CACHE_VOSK_DIR = Path.home() / ".cache" / "vosk"
CACHE_HF_DIR = Path.home() / ".cache" / "huggingface" / "hub"


def _normalizar_cmd(texto):
    """Pasa a minusculas, quita tildes y signos para comparar comandos de voz."""
    t = unicodedata.normalize("NFD", str(texto).lower())
    t = "".join(c for c in t if unicodedata.category(c) != "Mn")
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _parsear_lista_comandos(texto):
    lista = []
    for item in str(texto).split(","):
        norm = _normalizar_cmd(item)
        if norm and norm not in lista:
            lista.append(norm)
    return tuple(lista)


def _frase_para_vosk(frase):
    """Restaura tildes espanolas clave para el vocabulario de gramatica de Vosk."""
    t = re.sub(r"[^a-záéíóúüñ0-9\s]", " ", str(frase).lower())
    t = re.sub(r"\s+", " ", t).strip()
    reemplazos = {
        "microfono": "micrófono",
        "callate": "cállate",
    }
    pals = [reemplazos.get(p, p) for p in t.split()]
    return " ".join(pals)


def _crear_vocab_vosk(listas_comandos):
    vocab = set()
    for lista in listas_comandos:
        for frase in lista:
            f_vosk = _frase_para_vosk(frase)
            if f_vosk:
                vocab.add(f_vosk)
    vocab.add("[unk]")
    return sorted(vocab)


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
        self.modelo_whisper = e.get("modelo_whisper", "base").strip().lower()
        self.modo_rapido = self.parser.getboolean("escuchar", "modo_rapido", fallback=True)
        self.vocabulario = e.get("vocabulario", "").strip()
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
            "guardia": (_parsear_rgba(c.get("escuchar_guardia", ""), (139, 92, 246, 255)), blanco),
            "grabando": (_parsear_rgba(c.get("escuchar_grabando", ""), (239, 68, 68, 255)), blanco),
            "procesando": (_parsear_rgba(c.get("escuchar_procesando", ""), (234, 179, 8, 255)), oscuro),
            "desactivado": (_parsear_rgba(c.get("escuchar_desactivado", ""), (75, 85, 99, 230)), gris_claro),
        }

        cmd = self.parser["comandos"] if "comandos" in self.parser else {}
        self.comandos_voz = self.parser.getboolean("comandos", "activo", fallback=True)
        self.silencio_imprimir_s = max(0.6, self.parser.getfloat("comandos", "silencio_imprimir_s", fallback=0.75))
        self.auto_pegar_dictado = self.parser.getboolean("comandos", "auto_pegar_dictado", fallback=True)
        self.escritura_directo = self.parser.getboolean("comandos", "escritura_directo", fallback=True)
        self.sonido_confirmacion = self.parser.getboolean("comandos", "sonido_confirmacion", fallback=True)
        self.cmd_activar_comandos = _parsear_lista_comandos(
            cmd.get("activar_comandos", "escuchar, escucha")
        )
        self.cmd_salir_comandos = _parsear_lista_comandos(
            cmd.get("salir_comandos", "salir, apagar micro, cerrar micro, cerrar microfono, dejar de escuchar, deja de escuchar")
        )
        self.cmd_abrir_micro = _parsear_lista_comandos(
            cmd.get("abrir_micro", "escribir, escribe, dictar")
        )
        self.cmd_cerrar_micro = _parsear_lista_comandos(
            cmd.get("cerrar_micro", "fin, terminar, parar escribir")
        )
        self.cmd_copiar = _parsear_lista_comandos(cmd.get("copiar", "copiar, copia"))
        self.cmd_pegar = _parsear_lista_comandos(cmd.get("pegar", "pegar, pega"))
        self.cmd_enter = _parsear_lista_comandos(cmd.get("enter", "enter, intro, enviar"))
        self.cmd_enviar_en_escritura = _parsear_lista_comandos(
            cmd.get("enviar_en_escritura", "enviar, envia, enviar esto, pulsar enter, dale enter")
        )
        self.cmd_fin_enviar_en_escritura = _parsear_lista_comandos(
            cmd.get("fin_enviar_en_escritura", "fin envia, fin enviar, envia y fin, enviar y fin")
        )
        self.cmd_salto_en_escritura = _parsear_lista_comandos(
            cmd.get("salto_en_escritura", "saltar linea, salta linea, salto de linea, nueva linea, punto y aparte")
        )
        self.cmd_deletrear_en_escritura = _parsear_lista_comandos(
            cmd.get("deletrear_en_escritura", "deletrear, deletrea, letra por letra")
        )
        self.cmd_seleccionar_en_escritura = _parsear_lista_comandos(
            cmd.get("seleccionar_en_escritura", "seleccionar todo, selecciona todo, marcar todo")
        )
        self.cmd_corregir_en_escritura = _parsear_lista_comandos(
            cmd.get("corregir_en_escritura", "corregir eso, corregir esto, corrige eso, corrige esto")
        )
        self.cmd_borrar = _parsear_lista_comandos(cmd.get("borrar", "borrar, borra, borrar palabra, deshacer"))
        self.cmd_borrar_en_escritura = _parsear_lista_comandos(
            cmd.get("borrar_en_escritura", "borrar eso, borrar esto, borra eso, borra esto")
        )
        self.cmd_reproducir = _parsear_lista_comandos(cmd.get("reproducir", "reproducir, lee, leer, hablar"))
        self.cmd_parar_voz = _parsear_lista_comandos(cmd.get("parar_voz", "para, parar, calla, stop, detener"))
        self.cmd_cambiar_ventana = _parsear_lista_comandos(
            cmd.get("cambiar_ventana", "cambiar ventana, cambia ventana, otra ventana, siguiente ventana")
        )
        self.cmd_ir_ventana = _parsear_lista_comandos(
            cmd.get("ir_ventana", "seleccionar, selecciona, ventana, ir a, pon")
        )

        self.cmd_activos = {
            "escribir": self.parser.getboolean("panel_comandos", "escribir_activo", fallback=True),
            "copiar": self.parser.getboolean("panel_comandos", "copiar_activo", fallback=True),
            "pegar": self.parser.getboolean("panel_comandos", "pegar_activo", fallback=True),
            "enter": self.parser.getboolean("panel_comandos", "enter_activo", fallback=True),
            "borrar": self.parser.getboolean("panel_comandos", "borrar_activo", fallback=True),
            "reproducir": self.parser.getboolean("panel_comandos", "reproducir_activo", fallback=True),
            "parar_voz": self.parser.getboolean("panel_comandos", "parar_voz_activo", fallback=True),
            "cambiar_ventana": self.parser.getboolean("panel_comandos", "cambiar_ventana_activo", fallback=True),
        }

        self.comandos_extra = []
        if "comandos_extra" in self.parser:
            for nombre_k, val_k in self.parser["comandos_extra"].items():
                partes = [p.strip() for p in str(val_k).split("|")]
                if len(partes) >= 3:
                    frases_raw, tipo_c, valor_c = partes[0], partes[1].lower(), partes[2]
                    activo_c = True if len(partes) < 4 else (partes[3].lower() != "false")
                    frases_t = _parsear_lista_comandos(frases_raw)
                    if frases_t:
                        self.comandos_extra.append({
                            "nombre": nombre_k.strip(),
                            "frases": frases_t,
                            "frases_raw": frases_raw,
                            "tipo": tipo_c,
                            "valor": valor_c,
                            "activo": activo_c,
                        })

        self.guardar_log = self.parser.getboolean("registro", "guardar_log", fallback=True)
        self.max_lineas_log = max(200, self.parser.getint("registro", "max_lineas_log", fallback=2000))
        self.micro_movil = self.parser.getboolean("movil", "activo", fallback=True)
        self.puerto_movil = max(1024, min(65535, self.parser.getint("movil", "puerto", fallback=8765)))
        self.movil_ganancia_auto_max = max(1.0, self.parser.getfloat("movil", "ganancia_auto_max", fallback=25.0))
        self.movil_umbral_vad_mult = max(1.2, self.parser.getfloat("movil", "umbral_vad_mult", fallback=2.0))
        self.movil_filtros_auto = self.parser.getboolean("movil", "filtros_auto", fallback=False)
        self._perfiles_micro = {}
        self.ruta_micros_local = MICROFONOS_LOCAL_PATH
        self.parser_micros = configparser.ConfigParser()
        if self.ruta_micros_local.is_file():
            self.parser_micros.read(self.ruta_micros_local, encoding="utf-8")

    def obtener_perfil_micro(self, micro_id, es_movil=False):
        """Obtiene (o crea en microfonos.local.conf, ignorado por Git) el perfil individual de un microfono."""
        limpio = re.sub(r"[^a-z0-9_]+", "_", _normalizar_cmd(micro_id)).strip("_")[:40]
        if not limpio:
            limpio = "movil" if es_movil else "pc"
        if limpio in self._perfiles_micro:
            return self._perfiles_micro[limpio]

        seccion = f"micro:{limpio}"
        creado = False
        if seccion not in self.parser_micros:
            self.parser_micros[seccion] = {
                "ganancia_auto_max": str(self.movil_ganancia_auto_max if es_movil else self.ganancia_auto_max),
                "umbral_vad_mult": str(self.movil_umbral_vad_mult if es_movil else 1.9),
                "filtros_auto": "true" if (self.movil_filtros_auto if es_movil else self.filtros_auto) else "false",
            }
            creado = True

        gan_max = max(1.0, self.parser_micros.getfloat(seccion, "ganancia_auto_max", fallback=25.0 if es_movil else self.ganancia_auto_max))
        vad_mult = max(1.2, self.parser_micros.getfloat(seccion, "umbral_vad_mult", fallback=2.0 if es_movil else 1.9))
        filtros = self.parser_micros.getboolean(seccion, "filtros_auto", fallback=self.movil_filtros_auto if es_movil else self.filtros_auto)
        perfil = (limpio, gan_max, vad_mult, filtros)
        self._perfiles_micro[limpio] = perfil
        if creado:
            try:
                with open(self.ruta_micros_local, "w", encoding="utf-8") as fh:
                    self.parser_micros.write(fh)
            except Exception:
                pass
        return perfil

    def guardar_comandos(
        self,
        abrir_raw,
        cerrar_raw,
        copiar_raw,
        pegar_raw,
        enter_raw,
        borrar_raw,
        reproducir_raw,
        parar_voz_raw,
        cambiar_ventana_raw,
        activos,
        comandos_extra,
    ):
        if "comandos" not in self.parser:
            self.parser["comandos"] = {}
        if "panel_comandos" not in self.parser:
            self.parser["panel_comandos"] = {}
        self.parser["comandos"]["abrir_micro"] = abrir_raw.strip() or "escribir"
        self.parser["comandos"]["cerrar_micro"] = cerrar_raw.strip() or "fin"
        self.parser["comandos"]["copiar"] = copiar_raw.strip() or "copiar"
        self.parser["comandos"]["pegar"] = pegar_raw.strip() or "pegar"
        self.parser["comandos"]["enter"] = enter_raw.strip() or "enter"
        self.parser["comandos"]["borrar"] = borrar_raw.strip() or "borrar"
        self.parser["comandos"]["reproducir"] = reproducir_raw.strip() or "reproducir"
        self.parser["comandos"]["parar_voz"] = parar_voz_raw.strip() or "para"
        self.parser["comandos"]["cambiar_ventana"] = cambiar_ventana_raw.strip() or "cambiar ventana"

        for clave in ("escribir", "copiar", "pegar", "enter", "borrar", "reproducir", "parar_voz", "cambiar_ventana"):
            est = bool(activos.get(clave, True))
            self.cmd_activos[clave] = est
            self.parser["panel_comandos"][f"{clave}_activo"] = "true" if est else "false"

        self.parser["comandos_extra"] = {}
        nueva_lista = []
        for item in comandos_extra:
            nom = re.sub(r"[^a-zA-Z0-9_-]+", "_", str(item.get("nombre", "")).strip()).lower()
            frases_r = str(item.get("frases_raw", "")).strip()
            tipo_c = str(item.get("tipo", "texto")).strip().lower()
            val_c = str(item.get("valor", "")).strip()
            act_c = bool(item.get("activo", True))
            frases_t = _parsear_lista_comandos(frases_r)
            if nom and frases_t and val_c:
                self.parser["comandos_extra"][nom] = f"{frases_r} | {tipo_c} | {val_c} | {'true' if act_c else 'false'}"
                nueva_lista.append({
                    "nombre": nom,
                    "frases": frases_t,
                    "frases_raw": frases_r,
                    "tipo": tipo_c,
                    "valor": val_c,
                    "activo": act_c,
                })

        self.cmd_abrir_micro = _parsear_lista_comandos(self.parser["comandos"]["abrir_micro"])
        self.cmd_cerrar_micro = _parsear_lista_comandos(self.parser["comandos"]["cerrar_micro"])
        self.cmd_copiar = _parsear_lista_comandos(self.parser["comandos"]["copiar"])
        self.cmd_pegar = _parsear_lista_comandos(self.parser["comandos"]["pegar"])
        self.cmd_enter = _parsear_lista_comandos(self.parser["comandos"]["enter"])
        self.cmd_borrar = _parsear_lista_comandos(self.parser["comandos"]["borrar"])
        self.cmd_reproducir = _parsear_lista_comandos(self.parser["comandos"]["reproducir"])
        self.cmd_parar_voz = _parsear_lista_comandos(self.parser["comandos"]["parar_voz"])
        self.cmd_cambiar_ventana = _parsear_lista_comandos(self.parser["comandos"]["cambiar_ventana"])
        self.comandos_extra = nueva_lista

        try:
            with open(self.ruta, "w", encoding="utf-8") as fh:
                self.parser.write(fh)
        except Exception:
            pass

    def guardar_preferencias(
        self,
        hablar_habilitado,
        hablar_volumen,
        escuchar_habilitado,
        escuchar_ignorar_silencio=True,
        escuchar_filtros_auto=True,
        comandos_voz=True,
        auto_pegar_dictado=True,
        modo_rapido=True,
        escritura_directo=True,
    ):
        if "hablar" not in self.parser:
            self.parser["hablar"] = {}
        if "escuchar" not in self.parser:
            self.parser["escuchar"] = {}
        if "comandos" not in self.parser:
            self.parser["comandos"] = {}
        self.parser["hablar"]["habilitado"] = "true" if hablar_habilitado else "false"
        self.parser["hablar"]["volumen_pct"] = str(int(hablar_volumen))
        self.parser["escuchar"]["habilitado"] = "true" if escuchar_habilitado else "false"
        self.parser["escuchar"]["ignorar_silencio"] = "true" if escuchar_ignorar_silencio else "false"
        self.parser["escuchar"]["filtros_auto"] = "true" if escuchar_filtros_auto else "false"
        self.parser["escuchar"]["modo_rapido"] = "true" if modo_rapido else "false"
        self.parser["comandos"]["activo"] = "true" if comandos_voz else "false"
        self.parser["comandos"]["auto_pegar_dictado"] = "true" if auto_pegar_dictado else "false"
        self.parser["comandos"]["escritura_directo"] = "true" if escritura_directo else "false"
        try:
            with open(self.ruta, "w", encoding="utf-8") as fh:
                self.parser.write(fh)
        except Exception:
            pass


CFG = ConfigOndas()

_LOCK_LOG = threading.Lock()
_LOG_ESCRITURAS = 0


def registrar(categoria, mensaje):
    """Guarda eventos en REGISTROS/ondas_YYYYMMDD.log; al llegar a max_lineas_log elimina la mitad antigua."""
    global _LOG_ESCRITURAS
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
            _LOG_ESCRITURAS += 1
            if _LOG_ESCRITURAS % 20 == 0 and CFG.max_lineas_log > 0:
                with open(ruta_log, "r", encoding="utf-8", errors="replace") as fh:
                    lineas = fh.readlines()
                if len(lineas) >= CFG.max_lineas_log:
                    conservar = max(1, CFG.max_lineas_log // 2)
                    with open(ruta_log, "w", encoding="utf-8") as fh:
                        fh.writelines(lineas[-conservar:])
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
CMD_TOGGLE_COMANDOS_VOZ = 2006
CMD_TOGGLE_AUTO_PEGAR = 2007
CMD_TOGGLE_MODO_RAPIDO = 2008
CMD_TOGGLE_DIRECTO = 2009
CMD_PANEL_COMANDOS = 2010
CMD_REPRODUCIR_VOZ = 2011
CMD_TOGGLE_MICRO_MOVIL = 2012
CMD_CERRAR_AMBOS = 2099

VK_BACK = 0x08
VK_TAB = 0x09
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_LEFT = 0x25
VK_RETURN = 0x0D
VK_C = 0x43
VK_V = 0x56
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1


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
user32.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_size_t]
user32.keybd_event.restype = None
shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wt.BOOL
kernel32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
kernel32.GetModuleHandleW.restype = wt.HMODULE


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wt.LONG),
        ("dy", wt.LONG),
        ("mouseData", wt.DWORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wt.WORD),
        ("wScan", wt.WORD),
        ("dwFlags", wt.DWORD),
        ("time", wt.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wt.DWORD),
        ("wParamL", wt.WORD),
        ("wParamH", wt.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wt.DWORD),
        ("union", _INPUT_UNION),
    ]


user32.SendInput.argtypes = [wt.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wt.UINT


def enviar_tecla(vk_tecla):
    """Pulsa y suelta una tecla virtual de Windows (ej. VK_RETURN para Enter)."""
    try:
        user32.keybd_event(vk_tecla, 0, 0, 0)
        time.sleep(0.03)
        user32.keybd_event(vk_tecla, 0, KEYEVENTF_KEYUP, 0)
    except Exception as e:
        registrar("ERROR", f"No se pudo enviar tecla 0x{vk_tecla:02X}: {e}")


def enviar_atajo_ctrl(vk_tecla):
    """Envia Ctrl+<tecla> a la ventana activa de Windows (ej. Ctrl+C o Ctrl+V)."""
    try:
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        time.sleep(0.02)
        user32.keybd_event(vk_tecla, 0, 0, 0)
        time.sleep(0.03)
        user32.keybd_event(vk_tecla, 0, KEYEVENTF_KEYUP, 0)
        time.sleep(0.02)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
    except Exception as e:
        registrar("ERROR", f"No se pudo enviar Ctrl+0x{vk_tecla:02X}: {e}")


def ejecutar_atajo_texto(combo):
    """Ejecuta un atajo escrito como 'ctrl+z', 'ctrl+a', 'enter', 'tab', 'esc' o 'borrar'."""
    t = str(combo or "").strip().lower()
    especiales = {"enter": 0x0D, "intro": 0x0D, "tab": 0x09, "esc": 0x1B, "borrar": 0x08, "supr": 0x2E}
    if t in especiales:
        enviar_tecla(especiales[t])
        return
    if t.startswith("ctrl+"):
        resto = t[5:].strip()
        if len(resto) == 1 and resto.isalnum():
            enviar_atajo_ctrl(ord(resto.upper()))
        elif resto in especiales:
            enviar_atajo_ctrl(especiales[resto])


def enfocar_caja_texto_ventana_activa():
    """Usa Windows UI Automation para enfocar la caja de texto editable de la ventana activa."""
    try:
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        env = os.environ.copy()
        env["ONDAS_HWND"] = str(int(hwnd))
        ps = (
            "Add-Type -AssemblyName UIAutomationClient; "
            "Add-Type -AssemblyName UIAutomationTypes; "
            "$h = [IntPtr]([int64]$env:ONDAS_HWND); "
            "$root = [System.Windows.Automation.AutomationElement]::FromHandle($h); "
            "if (-not $root) { exit 0 }; "
            "$cEdit = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Edit); "
            "$cDoc = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::ControlTypeProperty, [System.Windows.Automation.ControlType]::Document); "
            "$cFoc = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::IsKeyboardFocusableProperty, $true); "
            "$cEn = New-Object System.Windows.Automation.PropertyCondition([System.Windows.Automation.AutomationElement]::IsEnabledProperty, $true); "
            "$orC = New-Object System.Windows.Automation.OrCondition($cEdit, $cDoc); "
            "$andC = New-Object System.Windows.Automation.AndCondition(@($orC, $cFoc, $cEn)); "
            "$items = $root.FindAll([System.Windows.Automation.TreeScope]::Descendants, $andC); "
            "$mejor = $null; $mejorScore = -1.0; "
            "foreach ($el in $items) { "
            "  try { "
            "    if ($el.Current.IsOffscreen) { continue }; "
            "    $r = $el.Current.BoundingRectangle; "
            "    if ([double]::IsInfinity($r.Width) -or $r.Width -lt 40 -or $r.Height -lt 14) { continue }; "
            "    $vp = $null; "
            "    if ($el.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$vp)) { "
            "      if ($vp.Current.IsReadOnly) { continue } "
            "    }; "
            "    $esEdit = ($el.Current.ControlType -eq [System.Windows.Automation.ControlType]::Edit); "
            "    $score = $r.Bottom + ($(if ($esEdit) { 2000.0 } else { 0.0 })); "
            "    if ($score -gt $mejorScore) { $mejorScore = $score; $mejor = $el } "
            "  } catch {} "
            "}; "
            "if ($mejor) { "
            "  try { $mejor.SetFocus(); Write-Output ('OK:' + $mejor.Current.ControlType.ProgrammaticName) } catch { Write-Output 'ERR_FOCUS' } "
            "}"
        )
        res = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps],
            env=env,
            creationflags=0x08000000,
            capture_output=True,
            text=True,
            timeout=3.5,
        )
        salida = (res.stdout or "").strip()
        if salida.startswith("OK:"):
            registrar("COMANDO", f"Auto-foco caja de texto OK ({salida})")
            return True
    except Exception as e:
        registrar("ERROR", f"Error en auto-foco UI Automation: {e}")
    return False


def listar_ventanas_abiertas():
    """Devuelve lista dinamica de (hwnd, titulo) de ventanas visibles reales en Windows."""
    ventanas = []
    EnumProc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    user32.EnumWindows.argtypes = [EnumProc, wt.LPARAM]
    user32.EnumWindows.restype = wt.BOOL
    user32.IsWindowVisible.argtypes = [wt.HWND]
    user32.IsWindowVisible.restype = wt.BOOL
    user32.GetWindowTextLengthW.argtypes = [wt.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wt.HWND, wt.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.IsIconic.argtypes = [wt.HWND]
    user32.IsIconic.restype = wt.BOOL
    user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wt.BOOL

    def _cb(hwnd, lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        largo = user32.GetWindowTextLengthW(hwnd)
        if largo <= 0:
            return True
        buf = ctypes.create_unicode_buffer(largo + 1)
        user32.GetWindowTextW(hwnd, buf, largo + 1)
        titulo = buf.value.strip()
        if titulo and titulo not in ("ONDAS", "Program Manager"):
            ventanas.append((int(hwnd), titulo))
        return True

    user32.EnumWindows(EnumProc(_cb), 0)
    return ventanas


def buscar_ventana_por_nombre(objetivo):
    """Busca dinamicamente la ventana abierta que mejor coincide con el nombre dictado."""
    import difflib

    obj = _normalizar_cmd(objetivo)
    if not obj or len(obj) < 2:
        return None, None

    # Equivalencias foneticas frecuentes al dictar nombres de apps en espanol
    sinonimos = {
        "antigravity": ("antigravity", "antigrati", "antigravit", "antigrav", "antigrat", "anti gravity"),
        "claude": ("claude", "cloud", "claud", "clod", "claudio"),
        "terminal": ("terminal", "powershell", "cmd", "simbolo del sistema", "consola", "windows powershell"),
        "youtube": ("youtube", "yutu", "yutub", "you tube"),
        "chrome": ("chrome", "crome", "navegador", "google chrome"),
        "vscode": ("visual studio code", "vscode", "visual", "codigo"),
        "explorador": ("explorador", "archivos", "carpetas"),
        "notas": ("bloc de notas", "notepad", "notas"),
    }
    terminos = {obj}
    for clave, vars_f in sinonimos.items():
        if obj == clave or any(v in obj or obj in v for v in vars_f):
            terminos.add(clave)
            terminos.update(vars_f)

    mejor_hwnd = None
    mejor_titulo = None
    mejor_score = 0.0

    for hwnd, titulo in listar_ventanas_abiertas():
        tnorm = _normalizar_cmd(titulo)
        if not tnorm:
            continue
        # Coincidencia directa por subcadena
        for term in terminos:
            if len(term) >= 3 and term in tnorm:
                score = 1.0 + (len(term) / max(10.0, float(len(tnorm))))
                if score > mejor_score:
                    mejor_score = score
                    mejor_hwnd = hwnd
                    mejor_titulo = titulo
        # Respaldo fuzzy por palabra del titulo
        if mejor_score < 1.0:
            for pal in tnorm.split():
                if len(pal) < 3:
                    continue
                ratio = difflib.SequenceMatcher(None, obj, pal).ratio()
                if ratio >= 0.68 and ratio > mejor_score:
                    mejor_score = ratio
                    mejor_hwnd = hwnd
                    mejor_titulo = titulo

    return mejor_hwnd, mejor_titulo


def enfocar_ventana_por_nombre(objetivo):
    """Trae al frente la ventana abierta que coincida con objetivo y enfoca su caja de texto."""
    hwnd, titulo = buscar_ventana_por_nombre(objetivo)
    if not hwnd:
        return None
    try:
        SW_RESTORE = 9
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        # Toque suave de Alt para que Windows permita SetForegroundWindow desde segundo plano
        scan_alt = user32.MapVirtualKeyW(VK_MENU, 0)
        user32.keybd_event(VK_MENU, scan_alt, 0, 0)
        user32.keybd_event(VK_MENU, scan_alt, KEYEVENTF_KEYUP, 0)
        user32.SetForegroundWindow(hwnd)

        def _foco_despues():
            time.sleep(0.20)
            enfocar_caja_texto_ventana_activa()

        threading.Thread(target=_foco_despues, daemon=True).start()
        return titulo
    except Exception as e:
        registrar("ERROR", f"No se pudo enfocar ventana '{titulo}': {e}")
        return None


def enviar_alt_tab():
    """Envia Alt+Tab para cambiar a la ventana anterior y enfoca su caja de texto via UI Automation."""
    try:
        scan_alt = user32.MapVirtualKeyW(VK_MENU, 0)
        scan_tab = user32.MapVirtualKeyW(VK_TAB, 0)
        user32.keybd_event(VK_MENU, scan_alt, 0, 0)
        time.sleep(0.02)
        user32.keybd_event(VK_TAB, scan_tab, 0, 0)
        time.sleep(0.03)
        user32.keybd_event(VK_TAB, scan_tab, KEYEVENTF_KEYUP, 0)
        time.sleep(0.02)
        user32.keybd_event(VK_MENU, scan_alt, KEYEVENTF_KEYUP, 0)

        def _foco_despues():
            time.sleep(0.20)
            enfocar_caja_texto_ventana_activa()

        threading.Thread(target=_foco_despues, daemon=True).start()
    except Exception as e:
        registrar("ERROR", f"No se pudo enviar Alt+Tab: {e}")


def borrar_ultima_palabra_teclado():
    """Borra la ultima palabra hacia la izquierda (Ctrl+Shift+Izquierda EXTENDEDKEY + Backspace)."""
    try:
        scan_ctrl = user32.MapVirtualKeyW(VK_CONTROL, 0)
        scan_shift = user32.MapVirtualKeyW(VK_SHIFT, 0)
        scan_left = user32.MapVirtualKeyW(VK_LEFT, 0)
        scan_back = user32.MapVirtualKeyW(VK_BACK, 0)
        user32.keybd_event(VK_CONTROL, scan_ctrl, 0, 0)
        user32.keybd_event(VK_SHIFT, scan_shift, 0, 0)
        time.sleep(0.015)
        user32.keybd_event(VK_LEFT, scan_left, KEYEVENTF_EXTENDEDKEY, 0)
        time.sleep(0.02)
        user32.keybd_event(VK_LEFT, scan_left, KEYEVENTF_EXTENDEDKEY | KEYEVENTF_KEYUP, 0)
        time.sleep(0.015)
        user32.keybd_event(VK_SHIFT, scan_shift, KEYEVENTF_KEYUP, 0)
        user32.keybd_event(VK_CONTROL, scan_ctrl, KEYEVENTF_KEYUP, 0)
        time.sleep(0.025)
        user32.keybd_event(VK_BACK, scan_back, 0, 0)
        time.sleep(0.02)
        user32.keybd_event(VK_BACK, scan_back, KEYEVENTF_KEYUP, 0)
    except Exception as e:
        registrar("ERROR", f"No se pudo borrar la ultima palabra: {e}")


def borrar_caracteres(n_chars):
    """Envia n_chars pulsaciones de Retroceso (Backspace) via SendInput para borrar la ultima frase."""
    n = int(n_chars)
    if n <= 0:
        return
    try:
        eventos = []
        for _ in range(n):
            ev_down = INPUT(type=INPUT_KEYBOARD)
            ev_down.union.ki = KEYBDINPUT(wVk=VK_BACK, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
            ev_up = INPUT(type=INPUT_KEYBOARD)
            ev_up.union.ki = KEYBDINPUT(wVk=VK_BACK, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
            eventos.extend((ev_down, ev_up))
        arr = (INPUT * len(eventos))(*eventos)
        user32.SendInput(len(eventos), arr, ctypes.sizeof(INPUT))
    except Exception as e:
        registrar("ERROR", f"No se pudieron borrar {n} caracteres: {e}")


def escribir_texto_unicode(texto):
    """Escribe texto directo donde esta el cursor via SendInput Unicode, SIN tocar el portapapeles."""
    if not texto:
        return
    try:
        eventos = []
        for ch in texto:
            if ch == "\r":
                continue
            if ch == "\n":
                # Shift+Enter: salto de linea real sin enviar el mensaje en chats
                sh_down = INPUT(type=INPUT_KEYBOARD)
                sh_down.union.ki = KEYBDINPUT(wVk=VK_SHIFT, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
                ev_down = INPUT(type=INPUT_KEYBOARD)
                ev_down.union.ki = KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=0, time=0, dwExtraInfo=0)
                ev_up = INPUT(type=INPUT_KEYBOARD)
                ev_up.union.ki = KEYBDINPUT(wVk=VK_RETURN, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
                sh_up = INPUT(type=INPUT_KEYBOARD)
                sh_up.union.ki = KEYBDINPUT(wVk=VK_SHIFT, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
                eventos.extend((sh_down, ev_down, ev_up, sh_up))
            else:
                code = ord(ch)
                if code <= 0xFFFF:
                    ev_down = INPUT(type=INPUT_KEYBOARD)
                    ev_down.union.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=0)
                    ev_up = INPUT(type=INPUT_KEYBOARD)
                    ev_up.union.ki = KEYBDINPUT(wVk=0, wScan=code, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=0)
                    eventos.append(ev_down)
                    eventos.append(ev_up)

        # Enviar en lotes de 64 eventos para maxima fluidez
        tam_lote = 64
        for i in range(0, len(eventos), tam_lote):
            lote = eventos[i:i + tam_lote]
            arr = (INPUT * len(lote))(*lote)
            user32.SendInput(len(lote), arr, ctypes.sizeof(INPUT))
            if i + tam_lote < len(eventos):
                time.sleep(0.005)
    except Exception as e:
        registrar("ERROR", f"No se pudo escribir texto por teclado: {e}")


def pitar_async(tonos):
    """Reproduce una breve confirmacion sonora sin bloquear el hilo actual."""
    if not CFG.sonido_confirmacion:
        return

    def _run():
        for freq, dur in tonos:
            try:
                winsound.Beep(int(freq), int(dur))
            except Exception:
                pass

    threading.Thread(target=_run, daemon=True).start()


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
        elif estado == "guardia":
            # Punto verde sutil indicando oido continuo de comandos activo
            d.ellipse((44, 10, 56, 22), fill=(74, 222, 128, 255))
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
        for est in ("listo", "guardia", "grabando", "procesando", "desactivado"):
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

        if vol_db < -40:
            nivel_vol = "susurro"
        elif vol_db < -31.5:
            nivel_vol = "voz_baja"
        elif vol_db < -25:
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
        elif jitter > 0.24 and shimmer > 0.45:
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

    def _duracion_voz_palabra(self, audio, t_ini, t_fin):
        """Mide los segundos reales con energia vocal dentro de [t_ini, t_fin] (ignora silencios de Whisper)."""
        if audio is None or len(audio) == 0:
            return max(0.05, t_fin - t_ini)
        i0 = max(0, int(t_ini * self.sr))
        i1 = min(len(audio), int(t_fin * self.sr))
        tramo = audio[i0:i1]
        if len(tramo) < 160:
            return max(0.05, t_fin - t_ini)

        paso = int(self.sr * 0.02)  # 20 ms
        rms_v = []
        for pos in range(0, len(tramo) - paso + 1, paso):
            seg = tramo[pos:pos + paso]
            rms_v.append(float(np.sqrt(np.mean(seg * seg) + 1e-12)))
        if not rms_v:
            return max(0.05, t_fin - t_ini)
        pico = max(rms_v)
        umbral = max(0.012, pico * 0.35)
        activos = sum(1 for r in rms_v if r >= umbral)
        return max(0.05, activos * 0.02)

    def _alargar_palabra(self, palabra, dur_voz_s, sens):
        """Alarga la vocal principal solo si la palabra fue estirada de verdad."""
        if len(palabra) < 2:
            return palabra
        umbral_dur = max(0.56, len(palabra) * 0.175) / sens
        if dur_voz_s < umbral_dur:
            return palabra

        ratio = dur_voz_s / max(umbral_dur, 0.05)
        extras = 2 if ratio < 1.55 else 3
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

        if es_susurro or vol_db < -40.0:
            # Limpiar parentesis individuales internos para evitar ((palabra...)...)
            txt_sus = re.sub(r"\(([^()]+?)\.\.\.\)", r"\1", txt)
            res = f"*susurra* ({txt_sus.lower()}...)"
        elif vol_db < -31.5:
            txt_baja = re.sub(r"\(([^()]+?)\.\.\.\)", r"\1", txt)
            res = f"*voz baja* ({txt_baja.lower()}...)"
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
                dur_voz = self._duracion_voz_palabra(audio, t0, t1)
                medidas.append({
                    "word": pal,
                    "start": t0,
                    "end": t1,
                    "dur": dur_voz,
                    "vol_db": v_db,
                    "pico_db": p_db,
                })

            if medidas:
                vols = [m["vol_db"] for m in medidas]
                vol_mediana = float(np.median(vols))
                umbral_enfasis_rel = 4.2 / sens
                umbral_baja_rel = 5.5 / sens

                # Eventos sonoros relevantes con timestamp:
                # sensibles para sonidos humanos expresivos (risa, tos, suspiro...) y estrictos para el resto
                sonidos_humanos_clave = {
                    "Risa", "Risita", "Risa burlona", "Carcajada", "Risita suave",
                    "Tos", "Carraspeo", "Estornudo", "Suspiro", "Hipo", "Bostezo",
                    "Aplauso", "Aplausos", "Chasquido de dedos", "Silbido", "Llanto",
                }
                umbral_hum = max(18.0, 26.0 / sens)
                umbral_otros = max(45.0, 58.0 / sens)
                eventos_voz = [
                    (t_s, n, p) for t_s, n, p in (eventos_ts or [])
                    if n not in ("Voz", "Silencio")
                    and n not in ruidos_fondo
                    and p >= (umbral_hum if n in sonidos_humanos_clave else umbral_otros)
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

                        # Enfasis por palabra individual (solo palabras con peso, sin ensuciar articulos)
                        if len(medidas) >= 2 and len(pal) >= 4:
                            if (m["vol_db"] - vol_mediana) >= umbral_enfasis_rel and m["pico_db"] > -12.0:
                                pal = pal.upper()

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
                        es_susurro_global and v_c < -38.0,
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

                # Evitar repetir la misma accion de rol consecutivamente (*corre el agua* *corre el agua*)
                limpias = []
                for p in partes_finales:
                    if not p:
                        continue
                    if limpias and p.startswith("*") and p.endswith("*") and limpias[-1] == p:
                        continue
                    limpias.append(p)
                salida_txt = " ".join(limpias).strip()
                if salida_txt and salida_txt[-1] not in ".?!…)*":
                    salida_txt += "."
                return salida_txt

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
            elif vol == "voz_baja":
                resultado = f"*voz baja* ({texto_limpio.lower()}...)"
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
                if palabras_ts and len(palabras_ts) >= 1:
                    t_ini = float(palabras_ts[0].get("start", 0.0))
                    t_fin = float(palabras_ts[-1].get("end", t_ini))
                    dur = max(0.5, t_fin - t_ini)
                else:
                    dur = duracion_s if duracion_s is not None else (datos.get("duracion_s") if datos else None)
                if dur is not None and dur > 0:
                    texto_rol = f"{texto_rol} ({max(1, int(round(dur)))}s)"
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
# Motor ESCUCHAR (microfono + comandos de voz + dictado continuo + Whisper/Vosk)
# =============================================================================

def _coincide_comando(texto_norm, frases):
    """Comprueba si alguna frase de comando aparece con limites de palabra."""
    if not texto_norm:
        return None
    for frase in sorted(frases, key=len, reverse=True):
        if re.search(rf"(?:^|\s){re.escape(frase)}(?:$|\s)", texto_norm):
            return frase
    return None


MAPA_DELETREO_ES = {
    "a": "a", "ah": "a",
    "b": "b", "be": "b", "ve": "b",
    "c": "c", "ce": "c", "se": "c",
    "d": "d", "de": "d",
    "e": "e", "eh": "e",
    "f": "f", "efe": "f",
    "g": "g", "ge": "g", "je": "g", "he": "g",
    "h": "h", "hache": "h", "ache": "h", "hacha": "h",
    "i": "i", "y": "i",
    "j": "j", "jota": "j",
    "k": "k", "ka": "k", "ca": "k",
    "l": "l", "ele": "l", "el": "l",
    "m": "m", "eme": "m", "me": "m",
    "n": "n", "ene": "n", "en": "n",
    "ñ": "ñ", "ene con tilde": "ñ", "eñe": "ñ",
    "o": "o", "oh": "o",
    "p": "p", "pe": "p",
    "q": "q", "cu": "q", "ku": "q",
    "r": "r", "erre": "r", "ere": "r",
    "s": "s", "ese": "s", "es": "s",
    "t": "t", "te": "t",
    "u": "u", "uh": "u",
    "v": "v", "uve": "v",
    "w": "w", "dobleuve": "w",
    "x": "x", "equis": "x", "ekis": "x",
    "ye": "y", "igriega": "y",
    "z": "z", "zeta": "z", "ceta": "z",
    "cero": "0", "uno": "1", "dos": "2", "tres": "3", "cuatro": "4",
    "cinco": "5", "seis": "6", "siete": "7", "ocho": "8", "nueve": "9",
    "punto": ".", "guion": "-", "barra": "/", "arroba": "@", "espacio": " ",
}


def _convertir_deletreo(texto):
    """Convierte letras dictadas en espanol ('ge i te hache u be') en una palabra pegada ('github')."""
    if not texto:
        return ""
    t = str(texto).lower().strip()
    t = re.sub(r"[.,;:¡!¿?\"'()\[\]…]+", " ", t)
    # Normalizar frases de 2 palabras antes de separar
    reemplazos_2 = (
        ("uve doble", " w "),
        ("doble uve", " w "),
        ("doble u", " w "),
        ("i griega", " ye "),
        ("y griega", " ye "),
        ("guion bajo", " _ "),
        ("guión bajo", " _ "),
    )
    for orig, rep in reemplazos_2:
        t = t.replace(orig, rep)
    salida = []
    for tok in t.split():
        if tok == "_":
            salida.append("_")
            continue
        if tok == "eñe":
            salida.append("ñ")
            continue
        norm = _normalizar_cmd(tok)
        if norm in MAPA_DELETREO_ES:
            salida.append(MAPA_DELETREO_ES[norm])
        elif len(tok) == 1:
            salida.append(tok)
        else:
            salida.append(tok)
    return "".join(salida).strip()


class CorrectorTextoES:
    """Corrector ortografico 100% local en espanol para el comando 'corregir eso'."""

    def __init__(self):
        self._sp = None
        self._lock = threading.Lock()

    def cargar(self):
        if SpellChecker is None:
            return False
        with self._lock:
            if self._sp is not None:
                return True
            self._sp = SpellChecker(language="es", distance=2)
            # Proteger vocabulario personalizado de config.conf
            extras = [w.strip().lower() for w in CFG.vocabulario.split(",") if w.strip()]
            if extras:
                self._sp.word_frequency.load_words(extras)
            return True

    def corregir(self, texto):
        if not texto or not texto.strip():
            return texto
        if not self.cargar():
            return texto

        lineas_out = []
        for linea in texto.splitlines():
            tokens = linea.split()
            corregidos = []
            prev_low = ""
            for tok in tokens:
                m = re.match(r"^([¿¡\"'(\[]*)([^\s.,;:!?\"')\]…]+)([.,;:!?\"')\]…]*)$", tok)
                if not m:
                    corregidos.append(tok)
                    prev_low = tok.lower()
                    continue
                pref, pal, suf = m.group(1), m.group(2), m.group(3)
                # No tocar siglas (GPU, CPU), numeros ni rutas/URLs
                if (
                    pal.isupper()
                    or any(ch.isdigit() for ch in pal)
                    or "/" in pal
                    or "\\" in pal
                    or "." in pal
                    or "_" in pal
                ):
                    nueva = pal
                else:
                    low = pal.lower()
                    if low in self._sp:
                        nueva = pal
                    else:
                        cand = None
                        if len(low) >= 6:
                            self._sp.distance = 1
                            cand = self._sp.correction(low)
                            self._sp.distance = 2
                        if not cand or cand == low:
                            cand = self._sp.correction(low)
                        nueva = cand if cand else pal
                        if pal[0].isupper() and nueva:
                            nueva = nueva[0].upper() + nueva[1:]
                # Quitar palabras duplicadas consecutivas ('el el' -> 'el')
                if nueva.lower() == prev_low and not pref and not suf:
                    continue
                corregidos.append(f"{pref}{nueva}{suf}")
                prev_low = nueva.lower()
            linea_c = " ".join(corregidos)
            if linea_c and linea_c[0].islower():
                linea_c = linea_c[0].upper() + linea_c[1:]
            lineas_out.append(linea_c)
        return "\n".join(lineas_out)


def _limpiar_palabras_directo(texto):
    """Convierte a minusculas limpias sin puntuacion artificial para escritura en directo."""
    if not texto:
        return []
    palabras = []
    for p in str(texto).split():
        limpia = re.sub(r"[.,;:¡!¿?\"'()\[\]…]+", "", p).strip().lower()
        if limpia:
            palabras.append(limpia)
    return palabras


def _quitar_comando_final(texto, palabras_ts, frases_cierre):
    """Elimina del final de un dictado la frase de cierre si se colo en la transcripcion."""
    if not texto:
        return texto, palabras_ts
    norm = _normalizar_cmd(texto)
    for frase in sorted(frases_cierre, key=len, reverse=True):
        if norm == frase:
            return "", []
        if norm.endswith(" " + frase):
            n_quitar = len(frase.split())
            pals_orig = texto.split()
            nuevo_txt = " ".join(pals_orig[:-n_quitar]).strip() if len(pals_orig) > n_quitar else ""
            nuevo_ts = palabras_ts[:-n_quitar] if palabras_ts and len(palabras_ts) > n_quitar else []
            return nuevo_txt, nuevo_ts
    return texto, palabras_ts


class MotorEscuchar:
    """Gestiona oido continuo de comandos (Vosk), dictado por silencios y grabacion manual."""

    def __init__(self, al_cambiar_estado, motor_hablar=None):
        self.al_cambiar_estado = al_cambiar_estado
        self.motor_hablar = motor_hablar
        self.habilitado = CFG.escuchar_habilitado
        self.micro_activo = False
        self.grabando = False
        self.dictado_continuo = False
        self.modo_deletreo = False
        self.procesando = False
        self.ignorar_silencio = CFG.ignorar_silencio
        self.filtros_auto = CFG.filtros_auto
        self.comandos_voz = CFG.comandos_voz
        self.auto_pegar_dictado = CFG.auto_pegar_dictado
        self.modo_rapido = CFG.modo_rapido
        self.escritura_directo = CFG.escritura_directo
        self.ultimo_comando_log = "—"
        self._historial_escritas = []
        self._chars_frase_actual = 0
        self._ultimo_borrado_ts = 0.0
        self._ultimo_enter_ts = 0.0
        self._ultimo_salto_ts = 0.0
        self._ultimo_sel_ts = 0.0
        self._ultimo_corr_ts = 0.0
        self._silenciar_hasta = 0.0
        self._corrector = CorrectorTextoES()
        self._movil_ultimo_ts = 0.0
        self._movil_origen = ""
        self._micro_pc_id = self._detectar_id_micro_pc()
        self._fuente_activa = self._micro_pc_id
        self._fuente_es_movil = False
        self._fuente_lock_hasta = 0.0
        self._fuentes_estado = {}  # id -> {"ruido": float, "snr": float, "ts": float, "es_movil": bool}
        self._lock_fuentes = threading.Lock()

        self._stream = None
        self._cola_audio = queue.Queue(maxsize=200)
        self._bloques_manual = []
        self._bloques_continuo = []
        self._modelo = None
        self._modelo_whisper = None
        self._modelo_es = None
        self._modelo_es_ts = None
        self._modelo_parakeet = None
        self._modelo_parakeet_ts = None
        self._lock = threading.Lock()
        self._lock_modelo = threading.Lock()
        self._lock_proceso = threading.Lock()
        self._lock_directo = threading.Lock()
        self._directo_gen = 0
        self._directo_prev_pals = []
        self._directo_emitidas = 0
        self._directo_ocupado = False
        self._ultimo_directo_ts = 0.0
        self._evento_detener_hilo = threading.Event()
        self._hilo_guardia = None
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

    def alternar_auto_pegar(self):
        with self._lock:
            self.auto_pegar_dictado = not self.auto_pegar_dictado
        self.al_cambiar_estado()

    def alternar_modo_rapido(self):
        with self._lock:
            self.modo_rapido = not self.modo_rapido
        self._consumir_directo()
        self.al_cambiar_estado()

    def alternar_escritura_directo(self):
        with self._lock:
            self.escritura_directo = not self.escritura_directo
        self._consumir_directo()
        self.al_cambiar_estado()

    def _directo_activo(self):
        motor_ok = (self._modelo_es is not None) or (
            CFG.motor_stt == "parakeet" and self._modelo_parakeet is not None
        )
        return bool(
            self.dictado_continuo
            and self.auto_pegar_dictado
            and self.modo_rapido
            and self.escritura_directo
            and motor_ok
        )

    def _consumir_directo(self):
        """Reinicia el estado de escritura en directo de forma atomica y devuelve palabras ya emitidas."""
        with self._lock_directo:
            emitidas = self._directo_emitidas
            self._directo_gen += 1
            self._directo_prev_pals = []
            self._directo_emitidas = 0
            self._directo_ocupado = False
            self._ultimo_directo_ts = 0.0
            return emitidas

    def _escribir_y_contar(self, texto):
        """Escribe texto directo y acumula su longitud para poder borrar la frase entera con 'borrar'."""
        if not texto:
            return
        escribir_texto_unicode(texto)
        with self._lock_directo:
            self._chars_frase_actual += len(texto.replace("\r", ""))

    def _cerrar_frase_historial(self):
        """Guarda la longitud de la frase recien terminada en el historial de borrado."""
        with self._lock_directo:
            if self._chars_frase_actual > 0:
                self._historial_escritas.append(self._chars_frase_actual)
                if len(self._historial_escritas) > 30:
                    self._historial_escritas.pop(0)
                self._chars_frase_actual = 0

    def borrar_ultima_frase(self):
        """Borra solo la ultima palabra con antirebote (evita doble borrado entre Vosk y FastConformer)."""
        ahora = time.time()
        with self._lock_directo:
            if (ahora - self._ultimo_borrado_ts) < 0.85:
                return 0
            self._ultimo_borrado_ts = ahora
        self._pausar_tras_comando(0.45)
        borrar_ultima_palabra_teclado()
        return 1

    def pulsar_enter_seguro(self):
        """Pulsa Enter con antirebote (evita doble envio entre Vosk y FastConformer)."""
        ahora = time.time()
        with self._lock_directo:
            if (ahora - self._ultimo_enter_ts) < 0.85:
                return 0
            self._ultimo_enter_ts = ahora
        self._pausar_tras_comando(0.45)
        enviar_tecla(VK_RETURN)
        return 1

    def pulsar_salto_linea_seguro(self):
        """Inserta un salto de linea (Shift+Enter) con antirebote sin enviar el mensaje."""
        ahora = time.time()
        with self._lock_directo:
            if (ahora - self._ultimo_salto_ts) < 0.85:
                return 0
            self._ultimo_salto_ts = ahora
        self._pausar_tras_comando(0.45)
        escribir_texto_unicode("\n")
        return 1

    def seleccionar_todo_seguro(self):
        """Envia Ctrl+A con antirebote para seleccionar todo el texto de la caja actual."""
        ahora = time.time()
        with self._lock_directo:
            if (ahora - self._ultimo_sel_ts) < 0.85:
                return 0
            self._ultimo_sel_ts = ahora
        self._pausar_tras_comando(0.45)
        enviar_atajo_ctrl(0x41)
        return 1

    def corregir_seleccion_seguro(self):
        """Captura la seleccion actual, la corrige en espanol offline y la reemplaza sin tocar el portapapeles."""
        ahora = time.time()
        with self._lock_directo:
            if (ahora - self._ultimo_corr_ts) < 0.90:
                return 0
            self._ultimo_corr_ts = ahora
        self._pausar_tras_comando(0.55)
        try:
            previo = pyperclip.paste()
        except Exception:
            previo = ""
        try:
            pyperclip.copy("")
            enviar_atajo_ctrl(VK_C)
            time.sleep(0.12)
            sel = pyperclip.paste()
        except Exception:
            sel = ""
        finally:
            try:
                if previo:
                    pyperclip.copy(previo)
            except Exception:
                pass
        if not sel or not sel.strip():
            return 0
        corregido = self._corrector.corregir(sel)
        if corregido and corregido != sel:
            escribir_texto_unicode(corregido)
            registrar("COMANDO", f"Corregir seleccion: '{sel.strip()}' -> '{corregido.strip()}'")
            return 1
        registrar("COMANDO", f"Corregir seleccion (sin cambios): '{sel.strip()}'")
        return 1

    def alternar_comandos_voz(self):
        with self._lock:
            self.comandos_voz = not self.comandos_voz
            if not self.comandos_voz:
                if self.dictado_continuo:
                    self.dictado_continuo = False
                    self.grabando = False
                    self._bloques_continuo = []
                if not self.grabando:
                    self._cerrar_stream()
            else:
                if self.habilitado:
                    self._asegurar_stream_y_hilo()
        self.al_cambiar_estado()

    def precargar_modelo_async(self):
        threading.Thread(target=self._precargar_silencioso, daemon=True).start()

    def _precargar_silencioso(self):
        es_ok = False
        if CFG.motor_stt in ("auto", "es", "fastconformer_es"):
            try:
                es_ok = self._buscar_modelo_es_local() is not None
            except Exception:
                pass
        parakeet_ok = False
        if not es_ok and CFG.motor_stt == "parakeet":
            try:
                parakeet_ok = self._buscar_modelo_parakeet_local() is not None
            except Exception:
                pass
        if not es_ok and not parakeet_ok and CFG.motor_stt in ("auto", "es", "fastconformer_es", "whisper"):
            try:
                self._buscar_modelo_whisper_local()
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
        try:
            self._corrector.cargar()
        except Exception:
            pass
        # Arrancar en Nivel 1 (ESCUCHAR): solo escucha 'escuchar' para subir a Nivel 2 (COMANDOS)
        with self._lock:
            if self.habilitado and self.comandos_voz:
                self._asegurar_stream_y_hilo()
        self.al_cambiar_estado()
        pitar_async([(523, 55), (659, 55), (784, 70), (1046, 110)])

    def _buscar_modelo_es_local(self):
        """Carga el modelo NVIDIA FastConformer CTC 100% solo espanol (int8, 0 VRAM)."""
        if onnx_asr is None:
            return None
        with self._lock_modelo:
            if self._modelo_es is not None:
                return self._modelo_es

            candidatos = []
            if MODELO_ES_DIR.is_dir():
                if any(MODELO_ES_DIR.glob("model*.onnx")):
                    candidatos.append(MODELO_ES_DIR)
                else:
                    for sub in sorted(MODELO_ES_DIR.iterdir()):
                        if sub.is_dir() and any(sub.glob("model*.onnx")):
                            candidatos.append(sub)

            if not candidatos:
                return None

            ruta_es = candidatos[0]
            quant = "int8" if any(ruta_es.glob("*int8*.onnx")) else None
            self._modelo_es = onnx_asr.load_model(
                "nemo-conformer-ctc",
                path=ruta_es,
                quantization=quant,
                providers=["CPUExecutionProvider"],
            )
            self._modelo_es_ts = self._modelo_es.with_timestamps()
            registrar("SISTEMA", f"Modelo FastConformer ES ({quant or 'fp32'}) solo espanol cargado: {ruta_es}")
            return self._modelo_es

    def _transcribir_onnx_con_ts(self, modelo, modelo_ts, audio_f32, rapido=False):
        onda = np.asarray(audio_f32, dtype=np.float32).flatten()
        if rapido:
            res = modelo.recognize(onda, sample_rate=FRECUENCIA_MUESTREO)
            return str(res or "").strip(), []

        res = modelo_ts.recognize(onda, sample_rate=FRECUENCIA_MUESTREO)
        texto = str(getattr(res, "text", "") or "").strip()
        tokens = list(getattr(res, "tokens", []) or [])
        ts = list(getattr(res, "timestamps", []) or [])
        palabras_ts = []
        if tokens and len(tokens) == len(ts):
            dur_audio = len(onda) / float(FRECUENCIA_MUESTREO)
            pal_act = ""
            t_ini = 0.0
            t_ult = 0.0
            for tok, t_val in zip(tokens, ts):
                t_f = float(t_val)
                empieza_nueva = tok.startswith(" ") or tok.startswith("▁")
                trozo = tok.lstrip(" ▁")
                if empieza_nueva and pal_act:
                    pal_limpia = re.sub(r"^[¿¡\"'(\[]+|[.,;:!?\"')\]…]+$", "", pal_act.strip())
                    if pal_limpia:
                        palabras_ts.append({"word": pal_limpia, "start": t_ini, "end": max(t_ini + 0.08, t_f)})
                    pal_act = trozo
                    t_ini = t_f
                else:
                    if not pal_act:
                        t_ini = t_f
                    pal_act += trozo
                t_ult = t_f
            if pal_act:
                pal_limpia = re.sub(r"^[¿¡\"'(\[]+|[.,;:!?\"')\]…]+$", "", pal_act.strip())
                if pal_limpia:
                    palabras_ts.append({"word": pal_limpia, "start": t_ini, "end": max(t_ini + 0.12, min(dur_audio, t_ult + 0.18))})
        return texto, palabras_ts

    def _transcribir_es(self, audio_f32, rapido=False):
        modelo = self._buscar_modelo_es_local()
        if modelo is None:
            return None, None
        return self._transcribir_onnx_con_ts(modelo, self._modelo_es_ts, audio_f32, rapido=rapido)

    def _transcribir_directo(self, audio_f32):
        if self._modelo_es is not None:
            txt, _ = self._transcribir_es(audio_f32, rapido=True)
            return "fastconformer_es", txt
        if CFG.motor_stt == "parakeet" and self._modelo_parakeet is not None:
            txt, _ = self._transcribir_parakeet(audio_f32, rapido=True)
            return "parakeet", txt
        return None, None

    def _buscar_modelo_parakeet_local(self):
        if onnx_asr is None:
            return None
        with self._lock_modelo:
            if self._modelo_parakeet is not None:
                return self._modelo_parakeet

            candidatos = []
            if MODELO_PARAKEET_DIR.is_dir():
                if any(MODELO_PARAKEET_DIR.glob("encoder*.onnx")):
                    candidatos.append(MODELO_PARAKEET_DIR)
                else:
                    for sub in sorted(MODELO_PARAKEET_DIR.iterdir()):
                        if sub.is_dir() and any(sub.glob("encoder*.onnx")):
                            candidatos.append(sub)

            if not candidatos and CACHE_HF_DIR.is_dir():
                for repo in sorted(CACHE_HF_DIR.glob("models--*parakeet-tdt-0.6b-v3*")):
                    snaps = repo / "snapshots"
                    if snaps.is_dir():
                        for snap in sorted(snaps.iterdir()):
                            if snap.is_dir() and any(snap.glob("encoder*.onnx")):
                                candidatos.append(snap)

            if not candidatos:
                return None

            ruta_pk = candidatos[0]
            quant = "int8" if any(ruta_pk.glob("*int8*.onnx")) else None
            self._modelo_parakeet = onnx_asr.load_model(
                "nemo-parakeet-tdt-0.6b-v3",
                path=ruta_pk,
                quantization=quant,
                providers=["CPUExecutionProvider"],
            )
            self._modelo_parakeet_ts = self._modelo_parakeet.with_timestamps()
            registrar("SISTEMA", f"Modelo Parakeet TDT v3 ({quant or 'fp32'}) local cargado: {ruta_pk}")
            return self._modelo_parakeet

    def _transcribir_parakeet(self, audio_f32, rapido=False):
        modelo = self._buscar_modelo_parakeet_local()
        if modelo is None:
            return None, None
        onda = np.asarray(audio_f32, dtype=np.float32).flatten()
        if rapido:
            res = modelo.recognize(onda, sample_rate=FRECUENCIA_MUESTREO)
            return str(res or "").strip(), []

        res = self._modelo_parakeet_ts.recognize(onda, sample_rate=FRECUENCIA_MUESTREO)
        texto = str(getattr(res, "text", "") or "").strip()
        tokens = list(getattr(res, "tokens", []) or [])
        ts = list(getattr(res, "timestamps", []) or [])
        palabras_ts = []
        if tokens and len(tokens) == len(ts):
            dur_audio = len(onda) / float(FRECUENCIA_MUESTREO)
            pal_act = ""
            t_ini = 0.0
            t_ult = 0.0
            for idx_t, (tok, t_val) in enumerate(zip(tokens, ts)):
                t_f = float(t_val)
                empieza_nueva = tok.startswith(" ") or tok.startswith("▁")
                trozo = tok.lstrip(" ▁")
                if empieza_nueva and pal_act:
                    pal_limpia = re.sub(r"^[¿¡\"'(\[]+|[.,;:!?\"')\]…]+$", "", pal_act.strip())
                    if pal_limpia:
                        palabras_ts.append({"word": pal_limpia, "start": t_ini, "end": max(t_ini + 0.08, t_f)})
                    pal_act = trozo
                    t_ini = t_f
                else:
                    if not pal_act:
                        t_ini = t_f
                    pal_act += trozo
                t_ult = t_f
            if pal_act:
                pal_limpia = re.sub(r"^[¿¡\"'(\[]+|[.,;:!?\"')\]…]+$", "", pal_act.strip())
                if pal_limpia:
                    palabras_ts.append({"word": pal_limpia, "start": t_ini, "end": max(t_ini + 0.12, min(dur_audio, t_ult + 0.18))})
        return texto, palabras_ts

    def _buscar_modelo_whisper_local(self):
        if WhisperModel is None:
            return None
        with self._lock_modelo:
            if self._modelo_whisper is not None:
                return self._modelo_whisper

            candidatos = []
            rutas_busqueda = (
                (MODELO_WHISPER_BASE_DIR, MODELO_WHISPER_DIR)
                if CFG.modelo_whisper == "base"
                else (MODELO_WHISPER_DIR, MODELO_WHISPER_BASE_DIR)
            )
            for raiz_w in rutas_busqueda:
                if raiz_w.is_dir():
                    if (raiz_w / "model.bin").is_file():
                        candidatos.append(raiz_w)
                    else:
                        for sub in sorted(raiz_w.iterdir()):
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

            # CPU int8 multi-hilo: 100% offline, rapido y sin tocar VRAM de la GPU
            self._modelo_whisper = WhisperModel(
                str(candidatos[0]),
                device="cpu",
                compute_type="int8",
                cpu_threads=max(2, os.cpu_count() or 4),
                local_files_only=True,
            )
            registrar("SISTEMA", f"Modelo faster-whisper local cargado: {candidatos[0]}")
            return self._modelo_whisper

    def _transcribir_whisper(self, audio_f32, rapido=False):
        modelo = self._buscar_modelo_whisper_local()
        if modelo is None:
            return None, None
        kwargs_w = {
            "language": "es",
            "beam_size": 1,
            "word_timestamps": not rapido,
            "vad_filter": False,
            "condition_on_previous_text": False,
            "no_speech_threshold": 0.6,
            "compression_ratio_threshold": 2.2,
            "log_prob_threshold": -1.0,
        }
        if CFG.vocabulario:
            kwargs_w["initial_prompt"] = CFG.vocabulario
        segmentos, _ = modelo.transcribe(audio_f32, **kwargs_w)
        alucinaciones = (
            "amara.org",
            "subtitulos realizados",
            "subtítulos realizados",
            "subtitulos por",
            "subtítulos por",
            "suscribete al canal",
            "suscríbete al canal",
            "gracias por ver el video",
            "gracias por ver el vídeo",
            "gracias por ver",
        )
        alucinaciones_exactas = {
            "suscribete",
            "suscríbete",
            "gracias",
            "subtitulos",
            "subtítulos",
        }
        trozos = []
        palabras_ts = []
        for seg in segmentos:
            if getattr(seg, "no_speech_prob", 0.0) > 0.65:
                continue
            t_seg = (seg.text or "").strip()
            t_low = t_seg.lower()
            t_norm = _normalizar_cmd(t_seg)
            if not t_seg or any(a in t_low for a in alucinaciones) or t_norm in alucinaciones_exactas:
                continue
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
        if self.micro_activo:
            return "guardia"
        return "listo"

    def tooltip_actual(self):
        est = self.estado_actual()
        if est == "grabando" and self.dictado_continuo:
            return "ESCUCHAR [Nivel 3: ESCRIBIR] — Di 'fin' para volver a COMANDOS"
        mensajes = {
            "listo": "ESCUCHAR [Nivel 1: ESCUCHAR] — Di 'escuchar' o clic para entrar a COMANDOS",
            "guardia": "ESCUCHAR [Nivel 2: COMANDOS] — Di 'escribir', 'copiar', 'pegar', 'enter' o 'salir'",
            "grabando": "ESCUCHAR [Nivel 3: ESCRIBIR] — Di 'fin' o clic para parar",
            "procesando": "ESCUCHAR — Procesando...",
            "desactivado": "ESCUCHAR — Desactivado (clic derecho para activar)",
        }
        return mensajes[est]

    def _pausar_tras_comando(self, duracion_s=0.45):
        """Aplica un breve silencio de limpieza tras ejecutar un comando en escritura para no colar restos."""
        self._silenciar_hasta = max(self._silenciar_hasta, time.time() + duracion_s)

    def _detectar_id_micro_pc(self):
        """Obtiene dinamicamente el nombre del microfono de entrada activo en Windows."""
        try:
            info = sd.query_devices(kind="input")
            nom = str(info.get("name", "")).strip() if isinstance(info, dict) else ""
            if nom:
                return f"pc_{nom}"
        except Exception:
            pass
        return "pc_local"

    def movil_conectado(self):
        return (time.time() - self._movil_ultimo_ts) < 1.2

    def perfil_audio_actual(self):
        """Devuelve (micro_id, ganancia_max, mult_vad, usar_filtros) del microfono ganador actual."""
        with self._lock_fuentes:
            f_id = self._fuente_activa or self._micro_pc_id
            es_m = self._fuente_es_movil
        return CFG.obtener_perfil_micro(f_id, es_movil=es_m)

    def _evaluar_y_encolar_fuente(self, fuente_id, bloque_f32, es_movil=False):
        """Auto-calibra cada microfono (suelo_db..techo_db) y balancea siempre hacia el mas fuerte."""
        if not self.habilitado or bloque_f32 is None or len(bloque_f32) == 0:
            return
        ahora = time.time()
        if es_movil:
            self._movil_ultimo_ts = ahora
            self._movil_origen = str(fuente_id)

        # Medir nivel real en dB con piso seguro (-68 dB) para que ceros digitales nunca inflen el score
        rms = float(np.sqrt(np.mean(bloque_f32 * bloque_f32) + 1e-12))
        db = max(-68.0, 20.0 * math.log10(max(rms, 4e-4)))

        with self._lock_fuentes:
            est = self._fuentes_estado.get(fuente_id)
            if est is None:
                est = {
                    "suelo_db": db,
                    "techo_db": db + 16.0,
                    "fuerza": 0.0,
                    "ts": ahora,
                    "es_movil": es_movil,
                }
                self._fuentes_estado[fuente_id] = est

            # Auto-ajuste dinamico del rango de este microfono (suelo de ruido y techo de voz)
            if db < est["suelo_db"] + 6.0:
                est["suelo_db"] = 0.90 * est["suelo_db"] + 0.10 * db
            else:
                est["suelo_db"] = 0.996 * est["suelo_db"] + 0.004 * min(db, est["suelo_db"] + 4.0)

            if db > est["techo_db"]:
                est["techo_db"] = 0.70 * est["techo_db"] + 0.30 * db
            elif db > est["suelo_db"] + 8.0:
                est["techo_db"] = 0.992 * est["techo_db"] + 0.008 * db
            else:
                # Decaimiento muy lento si nadie habla cerca
                est["techo_db"] = max(est["suelo_db"] + 14.0, est["techo_db"] - 0.01)

            rango = max(14.0, est["techo_db"] - est["suelo_db"])
            fuerza = max(0.0, (db - est["suelo_db"]) / rango)
            est["fuerza"] = fuerza
            est["ts"] = ahora
            est["es_movil"] = es_movil

            # Limpiar fuentes desconectadas (> 1.5 s sin bloques)
            activas = {k: v for k, v in self._fuentes_estado.items() if (ahora - v["ts"]) < 1.5}
            self._fuentes_estado = activas

            actual = self._fuente_activa
            if actual not in activas:
                self._fuente_activa = fuente_id
                self._fuente_es_movil = es_movil
                self._fuente_lock_hasta = ahora + 0.30
            elif fuente_id != actual:
                f_actual = activas[actual]["fuerza"]
                # Balancear hacia el microfono con voz claramente mas fuerte
                margen = 0.18 if ahora < self._fuente_lock_hasta else 0.08
                if fuerza >= 0.30 and fuerza > (f_actual + margen):
                    self._fuente_activa = fuente_id
                    self._fuente_es_movil = es_movil
                    self._fuente_lock_hasta = ahora + 0.65
            else:
                if fuerza >= 0.30:
                    self._fuente_lock_hasta = ahora + 0.55

            es_ganador = (self._fuente_activa == fuente_id)

        if not es_ganador:
            return

        if self.grabando and not self.dictado_continuo:
            self._bloques_manual.append(bloque_f32)
        if self.comandos_voz or self.micro_activo or self.dictado_continuo:
            try:
                self._cola_audio.put_nowait(bloque_f32)
            except queue.Full:
                try:
                    self._cola_audio.get_nowait()
                    self._cola_audio.put_nowait(bloque_f32)
                except Exception:
                    pass

    def inyectar_audio_movil(self, bloque_f32, origen="movil"):
        """Recibe bloques 16 kHz mono desde cualquier movil y compite por cercania (SNR)."""
        self._evaluar_y_encolar_fuente(str(origen or "movil"), bloque_f32, es_movil=True)

    def _callback_audio(self, indata, frames, tiempo, status):
        bloque = indata.copy().flatten()
        self._evaluar_y_encolar_fuente(self._micro_pc_id, bloque, es_movil=False)

    def _asegurar_stream_y_hilo(self):
        if self._stream is None:
            try:
                self._stream = sd.InputStream(
                    samplerate=FRECUENCIA_MUESTREO,
                    channels=1,
                    blocksize=1600,  # 100 ms por bloque
                    dtype="float32",
                    callback=self._callback_audio,
                )
                self._stream.start()
            except Exception as e:
                self._stream = None
                registrar("ERROR", f"Error al iniciar microfono: {e}")
                return False

        if self._hilo_guardia is None or not self._hilo_guardia.is_alive():
            self._evento_detener_hilo.clear()
            self._hilo_guardia = threading.Thread(target=self._bucle_escucha_continua, daemon=True)
            self._hilo_guardia.start()
        return True

    def _cerrar_stream(self):
        stream = self._stream
        self._stream = None
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass

    def _crear_reconocedores_comandos(self):
        modelo = self._buscar_modelo_local()
        # Vocabulario COMPLETO de espanol (evita que palabras como 'aparecer' o 'espero'
        # se fuercen a 'para escuchar' por gramatica restringida)
        rec_guardia = vosk.KaldiRecognizer(modelo, FRECUENCIA_MUESTREO)
        rec_cierre = vosk.KaldiRecognizer(modelo, FRECUENCIA_MUESTREO)
        return rec_guardia, rec_cierre

    def _bucle_escucha_continua(self):
        """Hilo unificado: escucha comandos en guardia y gestiona silencios en dictado continuo."""
        rec_guardia = None
        rec_cierre = None
        sos_vad = signal.butter(4, [110.0, 3800.0], btype="bandpass", fs=FRECUENCIA_MUESTREO, output="sos")
        zi_vad = np.zeros((sos_vad.shape[0], 2), dtype=np.float64)
        ruido_ema = None
        gan_ema = 20.0
        tiempo_voz_trozo = 0.0
        tiempo_silencio = 0.0
        ultimo_cmd_ts = 0.0
        silenciar_hasta = 0.0
        modo_previo = None
        perfil_previo = None

        while not self._evento_detener_hilo.is_set():
            try:
                bloque = self._cola_audio.get(timeout=0.25)
            except queue.Empty:
                continue

            if not self.habilitado:
                continue

            # Ignorar audio en modo grabacion manual pura (clic izquierdo)
            if self.grabando and not self.dictado_continuo:
                continue

            if not self.comandos_voz and not self.micro_activo and not self.dictado_continuo:
                continue

            ahora = time.time()
            # Descartar audio justo tras nuestros propios pitidos o comandos en escritura
            if ahora < silenciar_hasta or ahora < self._silenciar_hasta:
                continue

            if rec_guardia is None:
                try:
                    rec_guardia, rec_cierre = self._crear_reconocedores_comandos()
                except Exception as e:
                    registrar("ERROR", f"No se pudo iniciar Vosk de comandos: {e}")
                    time.sleep(2.0)
                    continue

            modo_actual = "dictado" if self.dictado_continuo else "guardia"
            if modo_actual != modo_previo:
                rec_guardia.Reset()
                rec_cierre.Reset()
                tiempo_voz_trozo = 0.0
                tiempo_silencio = 0.0
                modo_previo = modo_actual

            # Paso-banda vocal orden 4 en streaming (hunde zumbido 50Hz -40dB sin tocar la voz)
            perfil_nom, gan_max_p, vad_mult_p, _ = self.perfil_audio_actual()
            if perfil_nom != perfil_previo:
                ruido_ema = None
                gan_ema = 2.0 if perfil_nom == "movil" else 20.0
                if perfil_previo is not None:
                    origen_txt = f" ({self._movil_origen})" if perfil_nom == "movil" and self._movil_origen else ""
                    registrar("SISTEMA", f"Cambio automatico de perfil de microfono: {perfil_previo} -> {perfil_nom}{origen_txt} (gan_max={gan_max_p}x, vad={vad_mult_p}x)")
                perfil_previo = perfil_nom

            filtrado, zi_vad = signal.sosfilt(sos_vad, bloque.astype(np.float64), zi=zi_vad)
            filtrado = filtrado.astype(np.float32)

            rms_f = float(np.sqrt(np.mean(filtrado * filtrado) + 1e-12))
            pico_b = float(np.max(np.abs(filtrado)) + 1e-6)
            dur_b = len(bloque) / float(FRECUENCIA_MUESTREO)

            # Calibracion 100% dinamica del suelo de ruido del microfono actual
            if ruido_ema is None:
                ruido_ema = max(1e-5, rms_f)

            umbral_vad = max(1e-4, ruido_ema * vad_mult_p)
            es_voz = rms_f >= umbral_vad
            if not es_voz:
                ruido_ema = 0.90 * ruido_ema + 0.10 * rms_f
            else:
                # Si el ruido de fondo sube muy lento, adaptarse suavemente
                ruido_ema = 0.997 * ruido_ema + 0.003 * min(rms_f, ruido_ema * 1.5)

            # Ganancia adaptativa segun el perfil del microfono activo (PC vs Movil)
            if es_voz:
                gan_obj = min(gan_max_p, max(1.0, 0.50 / pico_b))
                gan_ema = 0.65 * gan_ema + 0.35 * gan_obj
            bloque_amp = np.tanh(filtrado * gan_ema).astype(np.float32)
            pcm_bytes = np.clip(bloque_amp * 32767.0, -32768, 32767).astype(np.int16).tobytes()

            # Mientras el altavoz habla: bloquear dictado (anti-eco) pero escuchar 'para' para detener la voz
            if self.motor_hablar and self.motor_hablar.hablando:
                if tiempo_voz_trozo > 0.0 or self._bloques_continuo:
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    self._consumir_directo()
                rec_cierre.Reset()
                if CFG.cmd_activos.get("parar_voz", True):
                    txt_p = ""
                    es_final_p = False
                    if rec_guardia.AcceptWaveform(pcm_bytes):
                        txt_p = json.loads(rec_guardia.Result()).get("text", "")
                        es_final_p = True
                    else:
                        txt_p = json.loads(rec_guardia.PartialResult()).get("partial", "")
                    if es_final_p and txt_p.strip():
                        registrar("OIDO-VOZ", f"'{txt_p.strip()}'")
                    norm_p = _normalizar_cmd(txt_p)
                    cmd_par = _coincide_comando(norm_p, CFG.cmd_parar_voz) if norm_p else None
                    if cmd_par and (ahora - ultimo_cmd_ts) > 0.6:
                        ultimo_cmd_ts = ahora
                        silenciar_hasta = ahora + 0.35
                        rec_guardia.Reset()
                        self.ultimo_comando_log = f"parar voz ('{cmd_par}')"
                        registrar("COMANDO", f"Parar reproduccion de voz ('{cmd_par}')")
                        self.motor_hablar.parar_por_voz()
                        pitar_async([(420, 60)])
                else:
                    rec_guardia.Reset()
                continue

            # --- MODO DICTADO CONTINUO (abierto por voz "escuchar") ---
            if self.dictado_continuo:
                if es_voz:
                    tiempo_voz_trozo += dur_b
                    tiempo_silencio = 0.0
                    self._bloques_continuo.append(bloque)
                else:
                    if tiempo_voz_trozo > 0.0:
                        tiempo_silencio += dur_b
                        self._bloques_continuo.append(bloque)
                    else:
                        # Mantener 0.5s de pre-buffer antes de empezar a hablar para no cortar el inicio
                        self._bloques_continuo.append(bloque)
                        if len(self._bloques_continuo) > 5:
                            self._bloques_continuo.pop(0)

                # Comprobar comando explicito de cierre (vocabulario completo: sin falsos cortes)
                txt_cierre = ""
                es_final_c = False
                if rec_cierre.AcceptWaveform(pcm_bytes):
                    txt_cierre = json.loads(rec_cierre.Result()).get("text", "")
                    es_final_c = True
                else:
                    txt_cierre = json.loads(rec_cierre.PartialResult()).get("partial", "")
                if es_final_c and txt_cierre.strip():
                    registrar("OIDO-N3", f"[{perfil_nom}] '{txt_cierre.strip()}'")

                norm_c = _normalizar_cmd(txt_cierre)
                # Comando en vivo dentro de ESCRIBIR: 'borrar eso' / 'borrar esto' borra la ultima palabra sin salir
                cmd_bor_vivo = None
                if CFG.cmd_activos.get("borrar", True) and norm_c:
                    if es_final_c:
                        cmd_bor_vivo = _coincide_comando(norm_c, CFG.cmd_borrar_en_escritura)
                    else:
                        for fr in CFG.cmd_borrar_en_escritura:
                            if norm_c == fr or norm_c.endswith(" " + fr):
                                cmd_bor_vivo = fr
                                break

                if cmd_bor_vivo and (ahora - ultimo_cmd_ts) > 0.7:
                    ultimo_cmd_ts = ahora
                    self._pausar_tras_comando(0.45)
                    self.ultimo_comando_log = f"borrar palabra ('{cmd_bor_vivo}')"
                    registrar("COMANDO", f"Borrar ultima palabra en vivo ('{cmd_bor_vivo}')")
                    self._consumir_directo()
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    rec_cierre.Reset()
                    if self.borrar_ultima_frase():
                        self.ultimo_comando_log = f"borrar palabra ('{cmd_bor_vivo}')"
                        registrar("COMANDO", f"Borrar ultima palabra en vivo ('{cmd_bor_vivo}')")
                        pitar_async([(460, 45)])
                    continue

                # Comando conjunto dentro de ESCRIBIR: 'fin envia' -> suelta resto, pulsa Enter y vuelve a Nivel 2
                cmd_fe_vivo = None
                if CFG.cmd_activos.get("enter", True) and norm_c:
                    if es_final_c:
                        cmd_fe_vivo = _coincide_comando(norm_c, CFG.cmd_fin_enviar_en_escritura)
                    else:
                        for fr in CFG.cmd_fin_enviar_en_escritura:
                            if norm_c == fr or norm_c.endswith(" " + fr):
                                cmd_fe_vivo = fr
                                break

                if cmd_fe_vivo and (ahora - ultimo_cmd_ts) > 0.7:
                    ultimo_cmd_ts = ahora
                    self._pausar_tras_comando(0.45)
                    self.ultimo_comando_log = f"fin + enviar ('{cmd_fe_vivo}')"
                    registrar("COMANDO", f"Fin + Enviar en vivo ('{cmd_fe_vivo}')")
                    era_directo = self._directo_activo()
                    emitidas_prev = self._consumir_directo()
                    bloques_prev = self._bloques_continuo
                    n_quitar = min(len(bloques_prev), 8)
                    bloques_utiles = bloques_prev[:-n_quitar] if tiempo_voz_trozo >= 0.9 else []
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    with self._lock:
                        self.dictado_continuo = False
                        self.grabando = False
                    rec_cierre.Reset()
                    rec_guardia.Reset()
                    self.al_cambiar_estado()
                    if bloques_utiles and era_directo:
                        self._lanzar_directo_final(
                            bloques_utiles,
                            emitidas_prev=emitidas_prev,
                            poner_punto=False,
                            limpiar_cierre=True,
                            pulsar_enter=True,
                        )
                    else:
                        self.pulsar_enter_seguro()
                    pitar_async([(880, 45), (520, 75)])
                    continue

                # Comando en vivo dentro de ESCRIBIR: 'enviar' envia (Enter) sin salir de ESCRIBIR
                cmd_env_vivo = None
                if CFG.cmd_activos.get("enter", True) and norm_c:
                    if es_final_c:
                        cmd_env_vivo = _coincide_comando(norm_c, CFG.cmd_enviar_en_escritura)
                    else:
                        for fr in CFG.cmd_enviar_en_escritura:
                            if norm_c == fr or norm_c.endswith(" " + fr):
                                cmd_env_vivo = fr
                                break

                if cmd_env_vivo and (ahora - ultimo_cmd_ts) > 0.7:
                    ultimo_cmd_ts = ahora
                    self._pausar_tras_comando(0.45)
                    era_directo = self._directo_activo()
                    emitidas_prev = self._consumir_directo()
                    bloques_prev = self._bloques_continuo
                    n_quitar = min(len(bloques_prev), 5 if len(cmd_env_vivo.split()) == 1 else 9)
                    bloques_utiles = bloques_prev[:-n_quitar] if tiempo_voz_trozo >= 0.8 else []
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    rec_cierre.Reset()
                    self.ultimo_comando_log = f"enviar en vivo ('{cmd_env_vivo}')"
                    if bloques_utiles and era_directo:
                        self._lanzar_directo_final(
                            bloques_utiles,
                            emitidas_prev=emitidas_prev,
                            poner_punto=False,
                            limpiar_cierre=True,
                            pulsar_enter=True,
                        )
                    else:
                        if self.pulsar_enter_seguro():
                            registrar("COMANDO", f"Enviar (Enter) en vivo ('{cmd_env_vivo}')")
                            pitar_async([(880, 50)])
                    continue

                # Comando en vivo dentro de ESCRIBIR: 'saltar linea' inserta salto de linea (Shift+Enter)
                cmd_salto_vivo = None
                if norm_c:
                    if es_final_c:
                        cmd_salto_vivo = _coincide_comando(norm_c, CFG.cmd_salto_en_escritura)
                    else:
                        for fr in CFG.cmd_salto_en_escritura:
                            if norm_c == fr or norm_c.endswith(" " + fr):
                                cmd_salto_vivo = fr
                                break

                if cmd_salto_vivo and (ahora - ultimo_cmd_ts) > 0.7:
                    ultimo_cmd_ts = ahora
                    self._pausar_tras_comando(0.45)
                    era_directo = self._directo_activo()
                    emitidas_prev = self._consumir_directo()
                    bloques_prev = self._bloques_continuo
                    n_quitar = min(len(bloques_prev), 6 if len(cmd_salto_vivo.split()) <= 2 else 9)
                    bloques_utiles = bloques_prev[:-n_quitar] if tiempo_voz_trozo >= 0.8 else []
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    rec_cierre.Reset()
                    self.ultimo_comando_log = f"saltar linea ('{cmd_salto_vivo}')"
                    if bloques_utiles and era_directo:
                        self._lanzar_directo_final(
                            bloques_utiles,
                            emitidas_prev=emitidas_prev,
                            poner_punto=False,
                            limpiar_cierre=True,
                            pulsar_salto=True,
                        )
                    else:
                        if self.pulsar_salto_linea_seguro():
                            registrar("COMANDO", f"Salto de linea en vivo ('{cmd_salto_vivo}')")
                            pitar_async([(740, 45)])
                    continue

                # Comando en vivo dentro de ESCRIBIR: 'deletrear' activa deletreo para la siguiente palabra
                cmd_del_vivo = None
                if norm_c and not self.modo_deletreo:
                    if es_final_c:
                        cmd_del_vivo = _coincide_comando(norm_c, CFG.cmd_deletrear_en_escritura)
                    else:
                        for fr in CFG.cmd_deletrear_en_escritura:
                            if norm_c == fr or norm_c.endswith(" " + fr):
                                cmd_del_vivo = fr
                                break

                if cmd_del_vivo and (ahora - ultimo_cmd_ts) > 0.7:
                    ultimo_cmd_ts = ahora
                    self._pausar_tras_comando(0.45)
                    self._consumir_directo()
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    rec_cierre.Reset()
                    self.modo_deletreo = True
                    self.ultimo_comando_log = f"deletrear ('{cmd_del_vivo}')"
                    registrar("COMANDO", f"Modo deletreo activado ('{cmd_del_vivo}')")
                    pitar_async([(920, 40), (1180, 45)])
                    continue

                # Comando en vivo dentro de ESCRIBIR: 'seleccionar todo' envia Ctrl+A sin salir
                cmd_sel_vivo = None
                if norm_c and not self.modo_deletreo:
                    if es_final_c:
                        cmd_sel_vivo = _coincide_comando(norm_c, CFG.cmd_seleccionar_en_escritura)
                    else:
                        for fr in CFG.cmd_seleccionar_en_escritura:
                            if norm_c == fr or norm_c.endswith(" " + fr):
                                cmd_sel_vivo = fr
                                break

                if cmd_sel_vivo and (ahora - ultimo_cmd_ts) > 0.7:
                    ultimo_cmd_ts = ahora
                    self._pausar_tras_comando(0.45)
                    self._consumir_directo()
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    rec_cierre.Reset()
                    if self.seleccionar_todo_seguro():
                        self.ultimo_comando_log = f"seleccionar todo ('{cmd_sel_vivo}')"
                        registrar("COMANDO", f"Seleccionar todo Ctrl+A en vivo ('{cmd_sel_vivo}')")
                        pitar_async([(820, 45)])
                    continue

                # Comando en vivo dentro de ESCRIBIR: 'corregir eso' / 'corregir esto' corrige la seleccion
                cmd_corr_vivo = None
                if norm_c and not self.modo_deletreo:
                    if es_final_c:
                        cmd_corr_vivo = _coincide_comando(norm_c, CFG.cmd_corregir_en_escritura)
                    else:
                        for fr in CFG.cmd_corregir_en_escritura:
                            if norm_c == fr or norm_c.endswith(" " + fr):
                                cmd_corr_vivo = fr
                                break

                if cmd_corr_vivo and (ahora - ultimo_cmd_ts) > 0.7:
                    ultimo_cmd_ts = ahora
                    self._pausar_tras_comando(0.55)
                    self._consumir_directo()
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    rec_cierre.Reset()
                    if self.corregir_seleccion_seguro():
                        self.ultimo_comando_log = f"corregir seleccion ('{cmd_corr_vivo}')"
                        pitar_async([(880, 40), (1100, 50)])
                    continue

                cmd_fin = None
                if es_final_c:
                    cmd_fin = _coincide_comando(norm_c, CFG.cmd_cerrar_micro)
                elif norm_c:
                    for fr in CFG.cmd_cerrar_micro:
                        if norm_c == fr or norm_c.endswith(" " + fr):
                            cmd_fin = fr
                            break

                if cmd_fin and (ahora - ultimo_cmd_ts) > 0.8:
                    ultimo_cmd_ts = ahora
                    silenciar_hasta = ahora + 0.35
                    self.ultimo_comando_log = f"fin ('{cmd_fin}')"
                    registrar("COMANDO", f"Fin de escritura detectado ('{cmd_fin}')")
                    era_directo = self._directo_activo()
                    emitidas_prev = self._consumir_directo()
                    bloques_prev = self._bloques_continuo
                    # 'fin' dura ~0.35s (4 bloques); frases largas de cierre ~1.0s (10 bloques)
                    n_quitar = min(len(bloques_prev), 4 if len(cmd_fin.split()) == 1 else 10)
                    bloques_utiles = bloques_prev[:-n_quitar] if tiempo_voz_trozo >= 0.7 else []
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    with self._lock:
                        self.dictado_continuo = False
                        self.grabando = False
                    rec_cierre.Reset()
                    rec_guardia.Reset()
                    pitar_async([(620, 60), (420, 95)])
                    self.al_cambiar_estado()
                    if bloques_utiles:
                        if era_directo:
                            self._lanzar_directo_final(
                                bloques_utiles,
                                emitidas_prev=emitidas_prev,
                                poner_punto=False,
                                limpiar_cierre=True,
                            )
                        else:
                            self._lanzar_procesado(
                                bloques_utiles,
                                auto_pegar=self.auto_pegar_dictado,
                                recortar_clic=False,
                                limpiar_cierre=True,
                            )
                    continue

                # Escritura en directo: confirmar y teclear cada palabra en cuanto termina
                # (en modo_deletreo esperamos al silencio para juntar todas las letras en una sola palabra)
                if self._directo_activo() and not self.modo_deletreo:
                    dur_buf = len(self._bloques_continuo) * dur_b
                    # Ventana deslizante corta para mantener inferencia siempre en ~100-300 ms
                    if (dur_buf >= 6.5 and tiempo_silencio >= 0.15) or dur_buf >= 8.5:
                        bloques_trozo = list(self._bloques_continuo)
                        emitidas_prev = self._consumir_directo()
                        self._bloques_continuo = []
                        tiempo_voz_trozo = 0.0
                        tiempo_silencio = 0.0
                        rec_cierre.Reset()
                        if bloques_trozo:
                            self._lanzar_directo_final(
                                bloques_trozo,
                                emitidas_prev=emitidas_prev,
                                poner_punto=False,
                                limpiar_cierre=True,
                            )
                        continue

                    if (
                        tiempo_voz_trozo >= 0.35
                        and tiempo_silencio < CFG.silencio_imprimir_s
                        and (ahora - self._ultimo_directo_ts) >= 0.25
                    ):
                        with self._lock_directo:
                            ocupado = self._directo_ocupado
                            if not ocupado:
                                self._directo_ocupado = True
                                self._ultimo_directo_ts = ahora
                                gen_actual = self._directo_gen
                        if not ocupado:
                            self._lanzar_directo_paso(list(self._bloques_continuo), gen_actual)

                # Si hubo voz y luego silencio >= silencio_imprimir_s -> imprimir este trozo
                if tiempo_voz_trozo >= 0.35 and tiempo_silencio >= CFG.silencio_imprimir_s:
                    sobrante = max(0, int((tiempo_silencio - 0.25) / dur_b))
                    bloques_trozo = self._bloques_continuo[:-sobrante] if 0 < sobrante < len(self._bloques_continuo) else list(self._bloques_continuo)
                    era_directo = self._directo_activo()
                    emitidas_prev = self._consumir_directo()
                    registrar(
                        "DICTADO",
                        f"Silencio detectado (voz={tiempo_voz_trozo:.2f}s, sil={tiempo_silencio:.2f}s, "
                        f"ruido={ruido_ema:.5f}, gan={gan_ema:.1f}x, directo={era_directo}) -> procesando {len(bloques_trozo)} bloques",
                    )
                    self._bloques_continuo = []
                    tiempo_voz_trozo = 0.0
                    tiempo_silencio = 0.0
                    rec_cierre.Reset()
                    if bloques_trozo:
                        es_deletreo = self.modo_deletreo
                        if es_deletreo:
                            self.modo_deletreo = False
                        if era_directo:
                            self._lanzar_directo_final(
                                bloques_trozo,
                                emitidas_prev=emitidas_prev,
                                poner_punto=True,
                                limpiar_cierre=True,
                                modo_deletreo=es_deletreo,
                            )
                        else:
                            self._lanzar_procesado(
                                bloques_trozo,
                                auto_pegar=self.auto_pegar_dictado,
                                recortar_clic=False,
                                limpiar_cierre=True,
                            )
                continue

            # --- NIVEL 1: ESCUCHAR (solo escucha 'escuchar' para pasar a Nivel 2: COMANDOS) ---
            if not self.micro_activo:
                txt_n1 = ""
                es_final_n1 = False
                if rec_guardia.AcceptWaveform(pcm_bytes):
                    txt_n1 = json.loads(rec_guardia.Result()).get("text", "")
                    es_final_n1 = True
                else:
                    txt_n1 = json.loads(rec_guardia.PartialResult()).get("partial", "")
                if es_final_n1 and txt_n1.strip():
                    registrar("OIDO-N1", f"[{perfil_nom}] '{txt_n1.strip()}'")

                norm_n1 = _normalizar_cmd(txt_n1)
                if not norm_n1 or (ahora - ultimo_cmd_ts) < 0.9:
                    continue

                n_pals_n1 = len(norm_n1.split())
                cmd_n1 = _coincide_comando(norm_n1, CFG.cmd_activar_comandos) if (es_final_n1 or norm_n1 in CFG.cmd_activar_comandos) else None
                if cmd_n1 and n_pals_n1 <= 3:
                    ultimo_cmd_ts = ahora
                    silenciar_hasta = ahora + 0.25
                    rec_guardia.Reset()
                    rec_cierre.Reset()
                    self.ultimo_comando_log = f"Nivel 2: COMANDOS ('{cmd_n1}')"
                    registrar("COMANDO", f"Nivel 1 -> Nivel 2 COMANDOS ('{cmd_n1}')")
                    with self._lock:
                        self.micro_activo = True
                        self.dictado_continuo = False
                        self.grabando = False
                    pitar_async([(660, 50), (880, 60)])
                    self.al_cambiar_estado()
                continue

            # --- NIVEL 2: COMANDOS (ejecuta acciones: escribir, copiar, pegar, enter, salir...) ---
            txt_cmd = ""
            es_final_g = False
            if rec_guardia.AcceptWaveform(pcm_bytes):
                txt_cmd = json.loads(rec_guardia.Result()).get("text", "")
                es_final_g = True
            else:
                txt_cmd = json.loads(rec_guardia.PartialResult()).get("partial", "")
            if es_final_g and txt_cmd.strip():
                registrar("OIDO-N2", f"[{perfil_nom}] '{txt_cmd.strip()}'")

            norm_cmd = _normalizar_cmd(txt_cmd)
            if not norm_cmd or (ahora - ultimo_cmd_ts) < 1.2:
                continue

            # Exigir frase limpia (evitar disparos por palabras sueltas en medio de otra frase)
            n_pals = len(norm_cmd.split())
            # Comando ESCRIBIR: detecta 'escribir' tanto solo como seguido de texto natural
            cmd_abr = None
            if CFG.cmd_activos.get("escribir", True):
                if es_final_g or norm_cmd in CFG.cmd_abrir_micro:
                    cmd_abr = _coincide_comando(norm_cmd, CFG.cmd_abrir_micro)
                else:
                    for fr in CFG.cmd_abrir_micro:
                        if norm_cmd == fr or norm_cmd.startswith(fr + " ") or norm_cmd.endswith(" " + fr):
                            cmd_abr = fr
                            break
            if cmd_abr and n_pals <= 5:
                ultimo_cmd_ts = ahora
                # Silencio minimo si dijo solo 'escribir'; 0 si ya viene hablando de seguido
                hablando_seguido = norm_cmd.startswith(cmd_abr + " ")
                silenciar_hasta = 0.0 if hablando_seguido else (ahora + 0.14)
                rec_guardia.Reset()
                rec_cierre.Reset()
                self._consumir_directo()
                self.ultimo_comando_log = f"escribir ('{cmd_abr}')"
                registrar("COMANDO", f"Iniciar escritura ('{cmd_abr}')")
                with self._lock:
                    self._bloques_continuo = []
                    self.dictado_continuo = True
                    self.grabando = True
                if not hablando_seguido:
                    pitar_async([(780, 45), (980, 55)])
                self.al_cambiar_estado()
                continue

            cmd_cop = None
            if CFG.cmd_activos.get("copiar", True):
                cmd_cop = _coincide_comando(norm_cmd, CFG.cmd_copiar) if (es_final_g or norm_cmd in CFG.cmd_copiar) else None
            if cmd_cop and n_pals <= 3:
                ultimo_cmd_ts = ahora
                silenciar_hasta = ahora + 0.40
                rec_guardia.Reset()
                self.ultimo_comando_log = f"copiar ('{cmd_cop}')"
                registrar("COMANDO", f"Copiar al portapapeles ('{cmd_cop}')")
                enviar_atajo_ctrl(VK_C)
                pitar_async([(1046, 55)])
                continue

            cmd_peg = None
            if CFG.cmd_activos.get("pegar", True):
                cmd_peg = _coincide_comando(norm_cmd, CFG.cmd_pegar) if (es_final_g or norm_cmd in CFG.cmd_pegar) else None
            if cmd_peg and n_pals <= 3:
                ultimo_cmd_ts = ahora
                silenciar_hasta = ahora + 0.40
                rec_guardia.Reset()
                self.ultimo_comando_log = f"pegar ('{cmd_peg}')"
                registrar("COMANDO", f"Pegar desde portapapeles ('{cmd_peg}')")
                enviar_atajo_ctrl(VK_V)
                pitar_async([(660, 55)])
                continue

            cmd_ent = None
            if CFG.cmd_activos.get("enter", True):
                cmd_ent = _coincide_comando(norm_cmd, CFG.cmd_enter) if (es_final_g or norm_cmd in CFG.cmd_enter) else None
            if cmd_ent and n_pals <= 3:
                ultimo_cmd_ts = ahora
                silenciar_hasta = ahora + 0.40
                rec_guardia.Reset()
                self.ultimo_comando_log = f"enter ('{cmd_ent}')"
                registrar("COMANDO", f"Pulsar Enter ('{cmd_ent}')")
                enviar_tecla(VK_RETURN)
                pitar_async([(880, 50)])
                continue

            cmd_bor = None
            if CFG.cmd_activos.get("borrar", True):
                cmd_bor = _coincide_comando(norm_cmd, CFG.cmd_borrar) if (es_final_g or norm_cmd in CFG.cmd_borrar) else None
            if cmd_bor and n_pals <= 3:
                ultimo_cmd_ts = ahora
                silenciar_hasta = ahora + 0.40
                rec_guardia.Reset()
                self.borrar_ultima_frase()
                self.ultimo_comando_log = f"borrar palabra ('{cmd_bor}')"
                registrar("COMANDO", f"Borrar ultima palabra ('{cmd_bor}')")
                pitar_async([(480, 65)])
                continue

            cmd_rep = None
            if CFG.cmd_activos.get("reproducir", True):
                cmd_rep = _coincide_comando(norm_cmd, CFG.cmd_reproducir) if (es_final_g or norm_cmd in CFG.cmd_reproducir) else None
            if cmd_rep and n_pals <= 3:
                ultimo_cmd_ts = ahora
                silenciar_hasta = ahora + 0.40
                rec_guardia.Reset()
                self.ultimo_comando_log = f"reproducir ('{cmd_rep}')"
                registrar("COMANDO", f"Reproducir portapapeles por voz ('{cmd_rep}')")
                if self.motor_hablar:
                    self.motor_hablar.habilitado = True
                    self.motor_hablar.toggle_clic()
                continue

            cmd_ven = None
            if CFG.cmd_activos.get("cambiar_ventana", True):
                cmd_ven = _coincide_comando(norm_cmd, CFG.cmd_cambiar_ventana) if (es_final_g or norm_cmd in CFG.cmd_cambiar_ventana) else None
            if cmd_ven and n_pals <= 4:
                ultimo_cmd_ts = ahora
                silenciar_hasta = ahora + 0.40
                rec_guardia.Reset()
                self.ultimo_comando_log = f"cambiar ventana ('{cmd_ven}')"
                registrar("COMANDO", f"Cambiar ventana Alt+Tab ('{cmd_ven}')")
                enviar_alt_tab()
                pitar_async([(700, 45), (900, 45)])
                continue

            # Ir a ventana especifica por nombre: 'seleccionar claude', 'seleccionar youtube', 'ventana terminal'...
            if CFG.cmd_activos.get("cambiar_ventana", True) and es_final_g and n_pals >= 2 and n_pals <= 5:
                objetivo_ven = None
                for pref in CFG.cmd_ir_ventana:
                    if norm_cmd.startswith(pref + " "):
                        objetivo_ven = norm_cmd[len(pref) + 1:].strip()
                        break
                if objetivo_ven and objetivo_ven not in ("todo", "esto", "eso"):
                    titulo_ok = enfocar_ventana_por_nombre(objetivo_ven)
                    if titulo_ok:
                        ultimo_cmd_ts = ahora
                        silenciar_hasta = ahora + 0.40
                        rec_guardia.Reset()
                        self.ultimo_comando_log = f"ventana -> {titulo_ok[:32]}"
                        registrar("COMANDO", f"Enfocar ventana '{objetivo_ven}' -> '{titulo_ok}'")
                        pitar_async([(740, 45), (980, 55)])
                        continue

            cmd_sal = _coincide_comando(norm_cmd, CFG.cmd_salir_comandos) if (es_final_g or norm_cmd in CFG.cmd_salir_comandos) else None
            if cmd_sal and n_pals <= 4:
                ultimo_cmd_ts = ahora
                silenciar_hasta = ahora + 0.35
                rec_guardia.Reset()
                rec_cierre.Reset()
                self.ultimo_comando_log = f"Nivel 1: ESCUCHAR ('{cmd_sal}')"
                registrar("COMANDO", f"Nivel 2 -> Nivel 1 ESCUCHAR ('{cmd_sal}')")
                with self._lock:
                    self.micro_activo = False
                    self.dictado_continuo = False
                    self.grabando = False
                    self._bloques_continuo = []
                pitar_async([(520, 65), (360, 90)])
                self.al_cambiar_estado()
                continue

            # Comandos personalizados del Panel de Comandos
            for extra in CFG.comandos_extra:
                if not extra.get("activo", True):
                    continue
                fr_extra = _coincide_comando(norm_cmd, extra["frases"]) if (es_final_g or norm_cmd in extra["frases"]) else None
                if fr_extra and n_pals <= 5:
                    ultimo_cmd_ts = ahora
                    silenciar_hasta = ahora + 0.40
                    rec_guardia.Reset()
                    self.ultimo_comando_log = f"{extra['nombre']} ('{fr_extra}')"
                    registrar("COMANDO", f"Comando extra '{extra['nombre']}' ({extra['tipo']}={extra['valor']})")
                    if extra["tipo"] == "texto":
                        escribir_texto_unicode(extra["valor"])
                    elif extra["tipo"] == "atajo":
                        ejecutar_atajo_texto(extra["valor"])
                    pitar_async([(920, 55)])
                    break

    def toggle_escritura_panel(self):
        """Permite iniciar o terminar el modo escribir desde el Panel de Comandos."""
        with self._lock:
            if not self.habilitado:
                return
            if self.dictado_continuo:
                era_directo = self._directo_activo()
                emitidas_prev = self._consumir_directo()
                bloques = self._bloques_continuo
                self._bloques_continuo = []
                self.dictado_continuo = False
                self.grabando = False
                self.ultimo_comando_log = "fin (panel)"
                pitar_async([(620, 60), (420, 95)])
                self.al_cambiar_estado()
                if bloques and era_directo:
                    self._lanzar_directo_final(bloques, emitidas_prev=emitidas_prev, poner_punto=False, limpiar_cierre=True)
            else:
                self._consumir_directo()
                self._bloques_continuo = []
                self.micro_activo = True
                self.dictado_continuo = True
                self.grabando = True
                self.ultimo_comando_log = "escribir (panel)"
                self._asegurar_stream_y_hilo()
                pitar_async([(780, 45), (980, 55)])
                self.al_cambiar_estado()

    def toggle_clic(self):
        """Clic izquierdo en el micro: activa o apaga el modo COMANDOS (no escribe hasta decir 'escribir')."""
        with self._lock:
            if not self.habilitado:
                return
            if not self.micro_activo and not self.grabando:
                if self.procesando:
                    return
                self._consumir_directo()
                self._bloques_continuo = []
                self.micro_activo = True
                self.dictado_continuo = False
                self.grabando = False
                if not self._asegurar_stream_y_hilo():
                    self.micro_activo = False
                else:
                    self.ultimo_comando_log = "micro activado (modo comandos)"
                    registrar("ESCUCHAR", "Microfono activado en modo COMANDOS")
                    pitar_async([(660, 55), (880, 65)])
                self.al_cambiar_estado()
            else:
                era_dictado = self.dictado_continuo
                era_directo = self._directo_activo()
                emitidas_prev = self._consumir_directo()
                bloques = self._bloques_continuo
                self._bloques_continuo = []
                self.micro_activo = False
                self.dictado_continuo = False
                self.grabando = False
                if not self.comandos_voz:
                    self._cerrar_stream()
                self.ultimo_comando_log = "Nivel 1: ESCUCHAR (clic)"
                registrar("ESCUCHAR", "Nivel 1 ESCUCHAR (clic)")
                pitar_async([(520, 70), (360, 100)])
                self.al_cambiar_estado()
                if era_dictado and bloques:
                    if era_directo:
                        self._lanzar_directo_final(
                            bloques,
                            emitidas_prev=emitidas_prev,
                            poner_punto=False,
                            limpiar_cierre=True,
                        )
                    else:
                        self._lanzar_procesado(bloques, auto_pegar=self.auto_pegar_dictado, recortar_clic=True, limpiar_cierre=True)

    def _iniciar_grabacion_manual(self):
        self._bloques_manual = []
        self.dictado_continuo = False
        self.grabando = True
        if not self._asegurar_stream_y_hilo():
            self.grabando = False
        else:
            registrar("ESCUCHAR", "Inicio de grabacion manual")
        self.al_cambiar_estado()

    def _parar_grabacion_manual(self, descartar=False):
        self.grabando = False
        if not self.comandos_voz:
            self._cerrar_stream()
        bloques = self._bloques_manual
        self._bloques_manual = []

        if descartar or not bloques:
            self.al_cambiar_estado()
            return

        self._lanzar_procesado(bloques, auto_pegar=False, recortar_clic=True, limpiar_cierre=False)

    def _preparar_audio_directo(self, bloques):
        """Aplica filtros y ganancia automatica segun el perfil activo (PC o Movil)."""
        audio_bruto = np.concatenate(bloques, axis=0).flatten()
        duracion_total = len(audio_bruto) / float(FRECUENCIA_MUESTREO)
        _, gan_max_p, _, usar_filtros = self.perfil_audio_actual()
        if usar_filtros:
            audio_bruto = aplicar_filtros_auto(audio_bruto, FRECUENCIA_MUESTREO)
        p99 = float(np.percentile(np.abs(audio_bruto), 99))
        if p99 < 8e-4:
            return None, duracion_total, 1.0
        ganancia = min(gan_max_p, max(1.0, 0.60 / p99))
        audio_stt = np.tanh(audio_bruto * ganancia).astype(np.float32) if ganancia > 1.0 else audio_bruto.astype(np.float32)
        return audio_stt, duracion_total, ganancia

    def _lanzar_directo_paso(self, bloques, gen):
        threading.Thread(
            target=self._hilo_directo_paso,
            args=(bloques, gen),
            daemon=True,
        ).start()

    def _hilo_directo_paso(self, bloques, gen):
        try:
            with self._lock_proceso:
                with self._lock_directo:
                    if gen != self._directo_gen or not self.dictado_continuo:
                        return
                audio_stt, dur_s, gan = self._preparar_audio_directo(bloques)
                if audio_stt is None:
                    return
                t0 = time.perf_counter()
                motor_d, texto = self._transcribir_directo(audio_stt)
                t_ms = int((time.perf_counter() - t0) * 1000)
                if not texto:
                    return

                # Respaldo de 'borrar eso' / 'borrar esto' en directo (borra palabra sin teclear el comando)
                if CFG.cmd_activos.get("borrar", True):
                    cmd_bor_d = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_borrar_en_escritura)
                    if cmd_bor_d and self.dictado_continuo:
                        self._consumir_directo()
                        with self._lock:
                            self._bloques_continuo = []
                        if self.borrar_ultima_frase():
                            registrar("COMANDO", f"Borrar ultima palabra en directo ('{cmd_bor_d}')")
                            pitar_async([(460, 45)])
                        return

                # Respaldo conjunto 'fin envia' en directo (suelta previo, pulsa Enter y vuelve a Nivel 2)
                if CFG.cmd_activos.get("enter", True):
                    cmd_fe_d = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_fin_enviar_en_escritura)
                    if cmd_fe_d and self.dictado_continuo:
                        texto_limpio, _ = _quitar_comando_final(texto, [], CFG.cmd_fin_enviar_en_escritura)
                        pals_limpias = _limpiar_palabras_directo(texto_limpio)
                        emitidas_prev = self._consumir_directo()
                        with self._lock:
                            self.dictado_continuo = False
                            self.grabando = False
                            self._bloques_continuo = []
                        self.al_cambiar_estado()
                        if len(pals_limpias) > emitidas_prev and self.habilitado:
                            resto = " ".join(pals_limpias[emitidas_prev:]).strip()
                            if resto:
                                self._escribir_y_contar(resto + " ")
                        if self.pulsar_enter_seguro():
                            registrar("COMANDO", f"Fin + Enviar en directo ('{cmd_fe_d}')")
                            pitar_async([(880, 45), (520, 75)])
                        return

                # Respaldo de 'enviar' en directo (suelta lo previo sin teclear 'enviar' y pulsa Enter)
                if CFG.cmd_activos.get("enter", True):
                    cmd_env_d = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_enviar_en_escritura)
                    if cmd_env_d and self.dictado_continuo:
                        texto_limpio, _ = _quitar_comando_final(texto, [], CFG.cmd_enviar_en_escritura)
                        pals_limpias = _limpiar_palabras_directo(texto_limpio)
                        emitidas_prev = self._consumir_directo()
                        with self._lock:
                            self._bloques_continuo = []
                        if len(pals_limpias) > emitidas_prev and self.habilitado:
                            resto = " ".join(pals_limpias[emitidas_prev:]).strip()
                            if resto:
                                self._escribir_y_contar(resto + " ")
                        if self.pulsar_enter_seguro():
                            registrar("COMANDO", f"Enviar (Enter) en directo ('{cmd_env_d}')")
                            pitar_async([(880, 50)])
                        return

                # Respaldo de 'saltar linea' en directo (suelta lo previo y mete Shift+Enter)
                cmd_salto_d = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_salto_en_escritura)
                if cmd_salto_d and self.dictado_continuo:
                    texto_limpio, _ = _quitar_comando_final(texto, [], CFG.cmd_salto_en_escritura)
                    pals_limpias = _limpiar_palabras_directo(texto_limpio)
                    emitidas_prev = self._consumir_directo()
                    with self._lock:
                        self._bloques_continuo = []
                    if len(pals_limpias) > emitidas_prev and self.habilitado:
                        resto = " ".join(pals_limpias[emitidas_prev:]).strip()
                        if resto:
                            self._escribir_y_contar(resto + " ")
                    if self.pulsar_salto_linea_seguro():
                        registrar("COMANDO", f"Salto de linea en directo ('{cmd_salto_d}')")
                        pitar_async([(740, 45)])
                    return

                # Respaldo de 'seleccionar todo' en directo (Ctrl+A sin teclear el comando)
                cmd_sel_d = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_seleccionar_en_escritura)
                if cmd_sel_d and self.dictado_continuo:
                    self._consumir_directo()
                    with self._lock:
                        self._bloques_continuo = []
                    if self.seleccionar_todo_seguro():
                        registrar("COMANDO", f"Seleccionar todo Ctrl+A en directo ('{cmd_sel_d}')")
                        pitar_async([(820, 45)])
                    return

                # Respaldo de 'corregir eso' / 'corregir esto' en directo
                cmd_corr_d = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_corregir_en_escritura)
                if cmd_corr_d and self.dictado_continuo:
                    self._consumir_directo()
                    with self._lock:
                        self._bloques_continuo = []
                    if self.corregir_seleccion_seguro():
                        pitar_async([(880, 40), (1100, 50)])
                    return

                # Respaldo de cierre por voz detectado en directo
                cmd_cierre = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_cerrar_micro)
                if cmd_cierre and self.dictado_continuo:
                    registrar("COMANDO", f"Cerrar microfono detectado en directo ('{cmd_cierre}')")
                    texto_limpio, _ = _quitar_comando_final(texto, [], CFG.cmd_cerrar_micro)
                    pals_limpias = _limpiar_palabras_directo(texto_limpio)
                    emitidas_prev = self._consumir_directo()
                    with self._lock:
                        self.dictado_continuo = False
                        self.grabando = False
                        self._bloques_continuo = []
                    pitar_async([(620, 70), (420, 110)])
                    self.al_cambiar_estado()
                    if len(pals_limpias) > emitidas_prev and self.habilitado:
                        resto = " ".join(pals_limpias[emitidas_prev:]).strip()
                        if resto:
                            self._escribir_y_contar(resto + " ")
                    self._cerrar_frase_historial()
                    return

                pals = _limpiar_palabras_directo(texto)
                nuevas = []
                with self._lock_directo:
                    if gen != self._directo_gen or not self.dictado_continuo:
                        return
                    prev = self._directo_prev_pals
                    em = self._directo_emitidas
                    # Solo miramos a partir de las palabras ya emitidas (nunca se atasca si cambia una vieja)
                    max_terminadas = max(0, len(pals) - 1)
                    limite = em
                    while limite < max_terminadas and limite < len(prev) and pals[limite] == prev[limite]:
                        limite += 1
                    # Si ya hay 2+ palabras detras, la palabra ya termino aunque variara ligeramente
                    garantizado = max(0, len(pals) - 2)
                    if garantizado > limite:
                        limite = garantizado
                    # Si la ultima palabra terminada puede ser el inicio de un comando de 2 palabras
                    # ('borra eso', 'saltar linea', 'enviar esto'), esperamos 1 palabra mas para no teclearla
                    prefijos_cmd = {"borra", "borrar", "saltar", "salta", "salto", "sato", "sorta", "santa", "nueva", "enviar", "envia", "seleccionar", "selecciona", "marcar", "corregir", "corrige"}
                    while limite > em and limite == len(pals) - 1 and _normalizar_cmd(pals[limite - 1]) in prefijos_cmd:
                        limite -= 1
                    if limite > em:
                        nuevas = pals[em:limite]
                        self._directo_emitidas = limite
                    self._directo_prev_pals = pals

                if nuevas and self.habilitado:
                    lote = " ".join(nuevas)
                    self._escribir_y_contar(lote + " ")
                    registrar(
                        "DICTADO",
                        f"directo paso (+{len(nuevas)} pal, dur={dur_s:.1f}s, {t_ms}ms, gan={gan:.1f}x) -> '{lote}'",
                    )
        except Exception as e:
            registrar("ERROR", f"Error en escritura en directo: {e}")
        finally:
            with self._lock_directo:
                if gen == self._directo_gen:
                    self._directo_ocupado = False

    def _lanzar_directo_final(self, bloques, emitidas_prev=0, poner_punto=True, limpiar_cierre=True, pulsar_enter=False, pulsar_salto=False, modo_deletreo=False):
        threading.Thread(
            target=self._hilo_directo_final,
            args=(bloques, emitidas_prev, poner_punto, limpiar_cierre, pulsar_enter, pulsar_salto, modo_deletreo),
            daemon=True,
        ).start()

    def _hilo_directo_final(self, bloques, emitidas_prev=0, poner_punto=True, limpiar_cierre=True, pulsar_enter=False, pulsar_salto=False, modo_deletreo=False):
        with self._lock_proceso:
            try:
                audio_stt, dur_s, gan = self._preparar_audio_directo(bloques)
                if audio_stt is None:
                    return
                t0 = time.perf_counter()
                motor_d, texto = self._transcribir_directo(audio_stt)
                t_ms = int((time.perf_counter() - t0) * 1000)
                if not texto:
                    return

                if CFG.cmd_activos.get("borrar", True):
                    cmd_bor_f = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_borrar_en_escritura)
                    if cmd_bor_f:
                        if self.borrar_ultima_frase():
                            registrar("COMANDO", f"Borrar ultima palabra al cerrar bloque ('{cmd_bor_f}')")
                            pitar_async([(460, 45)])
                        return

                if CFG.cmd_activos.get("enter", True):
                    cmd_fe_f = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_fin_enviar_en_escritura)
                    if cmd_fe_f:
                        pulsar_enter = True
                        if self.dictado_continuo:
                            self._consumir_directo()
                            with self._lock:
                                self.dictado_continuo = False
                                self.grabando = False
                                self._bloques_continuo = []
                            self.al_cambiar_estado()
                        texto, _ = _quitar_comando_final(texto, [], CFG.cmd_fin_enviar_en_escritura)

                if CFG.cmd_activos.get("enter", True):
                    cmd_env_f = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_enviar_en_escritura)
                    if cmd_env_f:
                        pulsar_enter = True
                        texto, _ = _quitar_comando_final(texto, [], CFG.cmd_enviar_en_escritura)

                cmd_salto_f = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_salto_en_escritura)
                if cmd_salto_f:
                    pulsar_salto = True
                    texto, _ = _quitar_comando_final(texto, [], CFG.cmd_salto_en_escritura)

                cmd_sel_f = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_seleccionar_en_escritura)
                if cmd_sel_f:
                    if self.seleccionar_todo_seguro():
                        registrar("COMANDO", f"Seleccionar todo Ctrl+A al cerrar bloque ('{cmd_sel_f}')")
                        pitar_async([(820, 45)])
                    return

                cmd_corr_f = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_corregir_en_escritura)
                if cmd_corr_f:
                    if self.corregir_seleccion_seguro():
                        pitar_async([(880, 40), (1100, 50)])
                    return

                if limpiar_cierre:
                    cmd_cierre = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_cerrar_micro)
                    if cmd_cierre and self.dictado_continuo:
                        registrar("COMANDO", f"Cerrar microfono detectado en directo ('{cmd_cierre}')")
                        self._consumir_directo()
                        with self._lock:
                            self.dictado_continuo = False
                            self.grabando = False
                            self._bloques_continuo = []
                        pitar_async([(620, 70), (420, 110)])
                        self.al_cambiar_estado()
                    texto, _ = _quitar_comando_final(texto, [], CFG.cmd_cerrar_micro)
                    if not texto.strip():
                        return

                if modo_deletreo:
                    texto_del, _ = _quitar_comando_final(texto, [], CFG.cmd_deletrear_en_escritura)
                    palabra_del = _convertir_deletreo(texto_del)
                    if palabra_del and self.habilitado:
                        self._escribir_y_contar(palabra_del + " ")
                        self._cerrar_frase_historial()
                        pitar_async([(1046, 40)])
                    registrar(
                        "ESCUCHAR",
                        f"stt={motor_d or 'directo'} modo=deletreo dur={dur_s:.2f}s {t_ms}ms | bruto='{texto.strip()}' -> '{palabra_del}'",
                    )
                    return

                pals = _limpiar_palabras_directo(texto)
                restantes = pals[emitidas_prev:] if emitidas_prev < len(pals) else []
                lote = " ".join(restantes).strip()
                if lote and self.habilitado:
                    self._escribir_y_contar(lote + " ")
                self._cerrar_frase_historial()
                if pulsar_enter and self.pulsar_enter_seguro():
                    registrar("COMANDO", "Enviar (Enter) al cerrar bloque en directo")
                    pitar_async([(880, 50)])
                if pulsar_salto and self.pulsar_salto_linea_seguro():
                    registrar("COMANDO", "Salto de linea al cerrar bloque en directo")
                    pitar_async([(740, 45)])

                registrar(
                    "ESCUCHAR",
                    f"stt={motor_d or 'directo'} modo=directo dur={dur_s:.2f}s {t_ms}ms gan={gan:.1f}x "
                    f"emitidas_prev={emitidas_prev} | resto='{lote}' | total='{' '.join(pals)}'",
                )
            except Exception as e:
                registrar("ERROR", f"Error al finalizar escritura en directo: {e}")

    def _lanzar_procesado(self, bloques, auto_pegar=False, recortar_clic=True, limpiar_cierre=False):
        self.procesando = True
        self.al_cambiar_estado()
        threading.Thread(
            target=self._hilo_procesar,
            args=(bloques, auto_pegar, recortar_clic, limpiar_cierre),
            daemon=True,
        ).start()

    def _hilo_procesar(self, bloques, auto_pegar=False, recortar_clic=True, limpiar_cierre=False):
        with self._lock_proceso:
            try:
                audio_bruto = np.concatenate(bloques, axis=0).flatten()
                duracion_total = len(audio_bruto) / float(FRECUENCIA_MUESTREO)
                # Recortar los ultimos 0.18 s (clic del raton al parar manualmente)
                if recortar_clic and len(audio_bruto) > int(FRECUENCIA_MUESTREO * 0.65):
                    audio_bruto = audio_bruto[:-int(FRECUENCIA_MUESTREO * 0.18)]

                if self.filtros_auto:
                    audio_bruto = aplicar_filtros_auto(audio_bruto, FRECUENCIA_MUESTREO)

                # Ganancia automatica (Auto) segun el pico real del audio
                p99 = float(np.percentile(np.abs(audio_bruto), 99))
                # En dictado continuo, descartar silencio puro (< -62 dB) al instante sin gastar Whisper
                if auto_pegar and p99 < 8e-4:
                    return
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
                rapido = self.modo_rapido
                if CFG.motor_stt in ("auto", "es", "fastconformer_es"):
                    texto_e, pals_e = self._transcribir_es(audio_vosk, rapido=rapido)
                    if texto_e is not None:
                        motor_usado = "fastconformer_es"
                        texto = texto_e
                        palabras_ts = pals_e

                if motor_usado == "vosk" and CFG.motor_stt == "parakeet":
                    texto_p, pals_p = self._transcribir_parakeet(audio_vosk, rapido=rapido)
                    if texto_p is not None:
                        motor_usado = "parakeet"
                        texto = texto_p
                        palabras_ts = pals_p

                if motor_usado == "vosk" and CFG.motor_stt in ("auto", "es", "fastconformer_es", "whisper"):
                    texto_w, pals_w = self._transcribir_whisper(audio_vosk, rapido=rapido)
                    if texto_w is not None:
                        motor_usado = "whisper"
                        texto = texto_w
                        palabras_ts = pals_w

                if motor_usado == "vosk":
                    texto, palabras_ts = self._transcribir_vosk(audio_i16)

                if limpiar_cierre and texto:
                    # Respaldo con Whisper: si Vosk no oyo el cierre (lejos/ruido) pero Whisper si, cerrar micro!
                    cmd_cierre_w = _coincide_comando(_normalizar_cmd(texto), CFG.cmd_cerrar_micro)
                    if cmd_cierre_w and self.dictado_continuo:
                        registrar("COMANDO", f"Cerrar microfono detectado por Whisper ('{cmd_cierre_w}')")
                        with self._lock:
                            self.dictado_continuo = False
                            self.grabando = False
                            self._bloques_continuo = []
                        pitar_async([(620, 70), (420, 110)])
                        self.al_cambiar_estado()
                    texto, palabras_ts = _quitar_comando_final(texto, palabras_ts, CFG.cmd_cerrar_micro)
                    if cmd_cierre_w and not texto.strip():
                        return

                # Modo rapido: texto limpio y directo de Whisper sin YAMNet ni analisis prosodico
                if rapido:
                    salida = texto.strip()
                    if not salida:
                        return
                    if salida[0].islower():
                        salida = salida[0].upper() + salida[1:]
                    if salida[-1] not in ".?!…":
                        salida += "."
                    registrar(
                        "ESCUCHAR",
                        f"stt={motor_usado} modo={'rapido-cont' if auto_pegar else 'rapido-man'} "
                        f"dur={duracion_total:.2f}s gan={ganancia:.1f}x | salida='{salida}'",
                    )
                    if self.habilitado:
                        if auto_pegar:
                            self._escribir_y_contar(salida + " ")
                            self._cerrar_frase_historial()
                        else:
                            pyperclip.copy(salida)
                    return

                # En dictado continuo, si solo fue ruido/silencio sin palabras ni sonido claro, no ensuciar
                if auto_pegar and not texto.strip():
                    sonidos_tmp, _ = self._sonidos.clasificar_temporal(
                        audio_analisis, ignorar_silencio=self.ignorar_silencio
                    )
                    no_voc = [(n, p) for n, p in sonidos_tmp if n not in ("Voz", "Silencio") and p >= 45.0]
                    if not no_voc:
                        return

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
                    f"stt={motor_usado} modo={'continuo' if auto_pegar else 'manual'} dur={duracion_total:.2f}s "
                    f"gan={ganancia:.1f}x filtros_auto={self.filtros_auto} | "
                    f"texto_bruto='{texto}' | sonidos={sonidos} | eventos={eventos_ts} | "
                    f"metricas=({resumen_voz}) | salida='{salida}'",
                )

                if salida and self.habilitado:
                    if auto_pegar:
                        # Escribir directo donde esta el cursor SIN tocar el portapapeles ni pulsar Enter
                        self._escribir_y_contar(salida + " ")
                        self._cerrar_frase_historial()
                    else:
                        pyperclip.copy(salida)
            except Exception as e:
                registrar("ERROR", f"Error al procesar audio en ESCUCHAR: {e}")
            finally:
                self.procesando = False
                self.al_cambiar_estado()

    def alternar_habilitado(self):
        with self._lock:
            self.habilitado = not self.habilitado
            if not self.habilitado:
                self.micro_activo = False
                self.grabando = False
                self.dictado_continuo = False
                self._bloques_manual = []
                self._bloques_continuo = []
                self._consumir_directo()
                self._cerrar_stream()
            self.al_cambiar_estado()

    def detener_todo(self):
        with self._lock:
            self.habilitado = False
            self.micro_activo = False
            self.grabando = False
            self.dictado_continuo = False
            self._consumir_directo()
            self._evento_detener_hilo.set()
            self._cerrar_stream()
            self._bloques_manual = []
            self._bloques_continuo = []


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

            # Detectar acotaciones de rol (*susurra*, *voz baja*, *tose*, etc.) sin leer asteriscos
            es_susurro_rol = bool(re.search(r"\*[^*]*(?:susurr|voz baja)[^*]*\*", frase, re.IGNORECASE))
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

    def _obtener_texto_seleccion(self):
        """Captura el texto seleccionado con el raton sin perder el portapapeles previo (fallback: portapapeles)."""
        try:
            previo = pyperclip.paste()
        except Exception:
            previo = ""
        try:
            pyperclip.copy("")
            enviar_atajo_ctrl(VK_C)
            time.sleep(0.12)
            seleccion = pyperclip.paste()
        except Exception:
            seleccion = ""
        finally:
            try:
                if previo:
                    pyperclip.copy(previo)
            except Exception:
                pass
        if seleccion and seleccion.strip():
            return seleccion
        return previo

    def toggle_clic(self, leer_seleccion=True):
        with self._lock:
            if not self.habilitado:
                return
            if self.hablando:
                self._solicitar_parada()
                return

            if leer_seleccion:
                texto = self._obtener_texto_seleccion()
            else:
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

    def parar_por_voz(self):
        with self._lock:
            if self.hablando:
                self._solicitar_parada()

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
# Microfono por navegador del movil (HTTPS local + WebSocket RFC 6455 puro)
# =============================================================================

HTML_MICRO_MOVIL = """<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1,user-scalable=no">
<title>ONDAS v3 — Micro Móvil</title>
<style>
  * { box-sizing: border-box; font-family: system-ui, -apple-system, sans-serif; }
  body { margin: 0; min-height: 100vh; background: #0f172a; color: #f8fafc; display: flex; flex-direction: column; align-items: center; justify-content: center; padding: 24px; text-align: center; }
  h1 { margin: 0 0 8px; font-size: 1.5rem; }
  #estado { color: #94a3b8; margin-bottom: 28px; font-size: 1rem; min-height: 1.4em; }
  #btn { width: 210px; height: 210px; border-radius: 50%; border: none; background: #8b5cf6; color: #fff; font-size: 1.35rem; font-weight: 700; cursor: pointer; box-shadow: 0 12px 35px rgba(139,92,246,.45); transition: transform .12s, background .2s; }
  #btn:active { transform: scale(.95); }
  #btn.on { background: #ef4444; box-shadow: 0 12px 40px rgba(239,68,68,.55); }
  .barra { width: 260px; height: 14px; background: #1e293b; border-radius: 99px; overflow: hidden; margin-top: 24px; }
  #nivel { width: 0%; height: 100%; background: #22c55e; transition: width 60ms linear; }
  .ctrl { width: 260px; margin-top: 16px; text-align: left; background: #1e293b; padding: 12px 14px; border-radius: 12px; }
  .ctrl label { display: block; font-size: .88rem; color: #cbd5e1; margin-bottom: 6px; }
  p.tip { color: #64748b; font-size: .85rem; margin-top: 18px; max-width: 320px; }
</style>
</head>
<body>
  <h1>🎙️ ONDAS v3</h1>
  <div id="estado">Pulsa para usar el micro del móvil</div>
  <button id="btn">Micro ON</button>
  <div class="barra"><div id="nivel"></div></div>
  <div class="ctrl">
    <label>Nombre de este micro (opcional)</label>
    <input id="inNom" type="text" placeholder="ej. movil_salon" style="width:100%;padding:8px 10px;border-radius:6px;border:none;background:#0f172a;color:#f8fafc;font-size:.95rem;">
  </div>
  <p class="tip">Ajuste y balanceo 100% automáticos en ONDAS. Puedes dejar el micro del PC y varios móviles activos a la vez.</p>
<script>
let ws = null, ctx = null, worklet = null, src = null, stream = null, wakeLock = null, activo = false;
let cola = [];
const btn = document.getElementById('btn');
const est = document.getElementById('estado');
const niv = document.getElementById('nivel');
const inNom = document.getElementById('inNom');

if (localStorage.getItem('ondas_nom')) inNom.value = localStorage.getItem('ondas_nom');
inNom.oninput = () => {
  localStorage.setItem('ondas_nom', inNom.value.trim());
  if (ws && ws.readyState === 1 && inNom.value.trim()) ws.send('ID:' + inNom.value.trim());
};

const WORKLET_CODE = `
class OndasCapture extends AudioWorkletProcessor {
  process(inputs) {
    const inp = inputs[0];
    if (inp && inp[0] && inp[0].length > 0) {
      this.port.postMessage(inp[0]);
    }
    return true;
  }
}
registerProcessor('ondas-capture', OndasCapture);
`;

function remuestrear16k(input, srOrig) {
  if (srOrig === 16000) return input;
  const ratio = srOrig / 16000;
  const len = Math.floor(input.length / ratio);
  const out = new Float32Array(len);
  for (let i = 0; i < len; i++) {
    const pos = i * ratio;
    const idx = Math.floor(pos);
    const frac = pos - idx;
    const a = input[idx] || 0;
    const b = input[idx + 1] || a;
    out[i] = a + (b - a) * frac;
  }
  return out;
}

function parar() {
  activo = false;
  btn.classList.remove('on');
  btn.textContent = 'Micro ON';
  est.textContent = 'Desconectado (vuelve al micro del PC)';
  niv.style.width = '0%';
  if (wakeLock) { try { wakeLock.release(); } catch {} wakeLock = null; }
  if (worklet) { try { worklet.disconnect(); } catch {} worklet = null; }
  if (src) { try { src.disconnect(); } catch {} src = null; }
  if (ctx) { try { ctx.close(); } catch {} ctx = null; }
  if (stream) { stream.getTracks().forEach(t => t.stop()); stream = null; }
  if (ws) { try { ws.close(); } catch {} ws = null; }
  cola = [];
}

function enviarBloque(datos, sr) {
  if (!activo || !ws || ws.readyState !== 1) return;
  let suma = 0;
  for (let i = 0; i < datos.length; i++) suma += datos[i] * datos[i];
  const rms = Math.sqrt(suma / datos.length);
  niv.style.width = Math.min(100, Math.round(rms * 320)) + '%';
  const r16 = remuestrear16k(datos, sr);
  for (let i = 0; i < r16.length; i++) cola.push(r16[i]);
  while (cola.length >= 1600) {
    const bloque = new Float32Array(cola.splice(0, 1600));
    ws.send(bloque.buffer);
  }
}

async function iniciar() {
  try {
    est.textContent = 'Pidiendo permiso de micrófono...';
    stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        channelCount: 1,
        sampleRate: { ideal: 16000 },
        echoCancellation: false,
        noiseSuppression: true,
        autoGainControl: true,
        googHighpassFilter: true
      }
    });
    if ('wakeLock' in navigator) {
      try { wakeLock = await navigator.wakeLock.request('screen'); } catch {}
    }
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    ws = new WebSocket(proto + '//' + location.host + '/ws');
    ws.binaryType = 'arraybuffer';
    ws.onopen = async () => {
      activo = true;
      if (inNom.value.trim()) ws.send('ID:' + inNom.value.trim());
      btn.classList.add('on');
      btn.textContent = 'Micro OFF';
      try {
        ctx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
      } catch {
        ctx = new (window.AudioContext || window.webkitAudioContext)();
      }
      src = ctx.createMediaStreamSource(stream);
      if (ctx.audioWorklet) {
        const blob = new Blob([WORKLET_CODE], { type: 'application/javascript' });
        const urlW = URL.createObjectURL(blob);
        await ctx.audioWorklet.addModule(urlW);
        URL.revokeObjectURL(urlW);
        worklet = new AudioWorkletNode(ctx, 'ondas-capture');
        worklet.port.onmessage = (ev) => enviarBloque(ev.data, ctx.sampleRate);
        src.connect(worklet);
        est.textContent = '● Conectado (AudioWorklet ' + ctx.sampleRate + ' Hz)';
      } else {
        worklet = ctx.createScriptProcessor(2048, 1, 1);
        worklet.onaudioprocess = (ev) => enviarBloque(ev.inputBuffer.getChannelData(0), ctx.sampleRate);
        src.connect(worklet);
        worklet.connect(ctx.destination);
        est.textContent = '● Conectado (' + ctx.sampleRate + ' Hz)';
      }
    };
    ws.onclose = () => { if (activo) parar(); };
    ws.onerror = () => { est.textContent = 'Error de conexión WebSocket'; parar(); };
  } catch (e) {
    est.textContent = 'Error micro: ' + e.message;
    parar();
  }
}

btn.onclick = () => { if (activo) parar(); else iniciar(); };
</script>
</body>
</html>
"""


def _obtener_ip_lan():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("192.168.1.1", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


def _asegurar_cert_movil(ip_lan):
    """Genera 1 vez un certificado TLS local autofirmado (10 anos) para HTTPS en red local."""
    CERT_MOVIL_DIR.mkdir(parents=True, exist_ok=True)
    cert_path = CERT_MOVIL_DIR / "cert.pem"
    key_path = CERT_MOVIL_DIR / "key.pem"
    if cert_path.is_file() and key_path.is_file():
        return str(cert_path), str(key_path)

    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    clave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    sujeto = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ONDAS Local")])
    ahora = datetime.datetime.now(datetime.timezone.utc)
    san = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    try:
        san.append(x509.IPAddress(ipaddress.ip_address(ip_lan)))
    except Exception:
        pass
    cert = (
        x509.CertificateBuilder()
        .subject_name(sujeto)
        .issuer_name(sujeto)
        .public_key(clave.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(ahora - datetime.timedelta(days=1))
        .not_valid_after(ahora + datetime.timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(san), critical=False)
        .sign(clave, hashes.SHA256())
    )
    key_path.write_bytes(
        clave.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return str(cert_path), str(key_path)


class ServidorMicroMovil:
    """Servidor HTTPS + WebSocket ligero (sin dependencias extra) para usar el movil como microfono."""

    WS_MAGIC = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

    def __init__(self, motor_escuchar, puerto=8765):
        self.escuchar = motor_escuchar
        self.puerto = int(puerto)
        self.activo = False
        self.ip_lan = _obtener_ip_lan()
        self._sock = None
        self._ctx_ssl = None
        self._hilo = None
        self._detener = threading.Event()

    def url_actual(self):
        return f"https://{self.ip_lan}:{self.puerto}"

    def iniciar(self):
        if self.activo:
            return True
        try:
            self.ip_lan = _obtener_ip_lan()
            cert_p, key_p = _asegurar_cert_movil(self.ip_lan)
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(certfile=cert_p, keyfile=key_p)
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("0.0.0.0", self.puerto))
            sock.listen(6)
            sock.settimeout(1.0)
            self._ctx_ssl = ctx
            self._sock = sock
            self._detener.clear()
            self.activo = True
            self._hilo = threading.Thread(target=self._bucle_aceptar, daemon=True)
            self._hilo.start()
            registrar("SISTEMA", f"Micro movil HTTPS listo en {self.url_actual()}")
            return True
        except Exception as e:
            registrar("ERROR", f"No se pudo iniciar Micro movil HTTPS:{self.puerto}: {e}")
            self.detener()
            return False

    def detener(self):
        self._detener.set()
        self.activo = False
        sock = self._sock
        self._sock = None
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass

    def _bucle_aceptar(self):
        while not self._detener.is_set() and self._sock is not None:
            try:
                cli, addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._atender_cliente, args=(cli, addr), daemon=True).start()

    @staticmethod
    def _recv_exacto(conn, n):
        buf = bytearray()
        while len(buf) < n:
            trozo = conn.recv(n - len(buf))
            if not trozo:
                return None
            buf.extend(trozo)
        return bytes(buf)

    def _atender_cliente(self, cli, addr):
        conn = None
        try:
            cli.settimeout(5.0)
            conn = self._ctx_ssl.wrap_socket(cli, server_side=True)
            req = b""
            while b"\r\n\r\n" not in req and len(req) < 8192:
                trozo = conn.recv(2048)
                if not trozo:
                    return
                req += trozo
            cab = req.decode("utf-8", errors="ignore")
            primera = cab.splitlines()[0] if cab else ""
            headers = {}
            for linea in cab.splitlines()[1:]:
                if ":" in linea:
                    k, v = linea.split(":", 1)
                    headers[k.strip().lower()] = v.strip()

            if "websocket" in headers.get("upgrade", "").lower() and "sec-websocket-key" in headers:
                clave = headers["sec-websocket-key"]
                accept = base64.b64encode(hashlib.sha1((clave + self.WS_MAGIC).encode()).digest()).decode()
                resp = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                )
                conn.sendall(resp.encode())
                conn.settimeout(30.0)
                registrar("SISTEMA", f"Micro movil conectado desde {addr[0]}")
                self._bucle_ws(conn, addr[0])
                registrar("SISTEMA", f"Micro movil desconectado ({addr[0]})")
            else:
                cuerpo = HTML_MICRO_MOVIL.encode("utf-8")
                resp = (
                    "HTTP/1.1 200 OK\r\n"
                    "Content-Type: text/html; charset=utf-8\r\n"
                    f"Content-Length: {len(cuerpo)}\r\n"
                    "Connection: close\r\n\r\n"
                ).encode() + cuerpo
                conn.sendall(resp)
        except Exception:
            pass
        finally:
            try:
                (conn or cli).close()
            except Exception:
                pass

    def _bucle_ws(self, conn, origen="movil"):
        micro_id = f"movil_{origen}"
        while not self._detener.is_set():
            hdr = self._recv_exacto(conn, 2)
            if not hdr:
                break
            opcode = hdr[0] & 0x0F
            masked = (hdr[1] & 0x80) != 0
            length = hdr[1] & 0x7F
            if length == 126:
                ext = self._recv_exacto(conn, 2)
                if not ext:
                    break
                length = struct.unpack("!H", ext)[0]
            elif length == 127:
                ext = self._recv_exacto(conn, 8)
                if not ext:
                    break
                length = struct.unpack("!Q", ext)[0]
            mask = self._recv_exacto(conn, 4) if masked else b""
            payload = self._recv_exacto(conn, length) if length > 0 else b""
            if payload is None:
                break
            if masked and payload:
                arr = np.frombuffer(payload, dtype=np.uint8)
                m = np.frombuffer(mask, dtype=np.uint8)
                payload = (arr ^ m[np.arange(len(arr)) & 3]).tobytes()
            if opcode == 0x8:  # Close
                break
            if opcode == 0x9:  # Ping -> Pong
                conn.sendall(bytes([0x8A, 0x00]))
                continue
            if opcode == 0x1 and payload:  # Text frame: ID:<nombre_micro>
                txt_ws = payload.decode("utf-8", errors="ignore").strip()
                if txt_ws.startswith("ID:") and txt_ws[3:].strip():
                    micro_id = f"movil_{txt_ws[3:].strip()}"
                    registrar("SISTEMA", f"Micro movil identificado como '{micro_id}' ({origen})")
                continue
            if opcode == 0x2 and len(payload) >= 4:  # Binary Float32 PCM 16 kHz
                n_val = (len(payload) // 4) * 4
                bloque = np.frombuffer(payload[:n_val], dtype=np.float32).copy()
                self.escuchar.inyectar_audio_movil(bloque, origen=micro_id)


# =============================================================================
# Panel de Comandos de Voz (ONDAS v3 — ventana tkinter en hilo propio)
# =============================================================================

class PanelComandos:
    """Ventana interactiva para ver estado en vivo y gestionar comandos de voz."""

    def __init__(self, motor_escuchar, servidor_movil=None):
        self.escuchar = motor_escuchar
        self.servidor_movil = servidor_movil
        self._lock = threading.Lock()
        self._abierto = False
        self._root = None

    def abrir(self):
        with self._lock:
            if self._abierto and self._root is not None:
                try:
                    self._root.after(0, self._traer_al_frente)
                except Exception:
                    pass
                return
            self._abierto = True
        threading.Thread(target=self._hilo_ui, daemon=True).start()

    def _traer_al_frente(self):
        if self._root is not None:
            self._root.deiconify()
            self._root.lift()
            self._root.focus_force()

    def cerrar(self):
        with self._lock:
            root = self._root
            self._abierto = False
            self._root = None
        if root is not None:
            try:
                root.after(0, root.destroy)
            except Exception:
                pass

    def _hilo_ui(self):
        try:
            import tkinter as tk
            from tkinter import ttk, messagebox
        except Exception as e:
            registrar("ERROR", f"No se pudo abrir Panel de Comandos (tkinter): {e}")
            with self._lock:
                self._abierto = False
            return

        bg = "#0f172a"
        card = "#1e293b"
        fg = "#f8fafc"
        muted = "#94a3b8"
        acento = "#8b5cf6"
        verde = "#22c55e"
        rojo = "#ef4444"

        root = tk.Tk()
        root.title("ONDAS v3 — Panel de Comandos")
        root.geometry("760x620")
        root.minsize(680, 540)
        root.configure(bg=bg)

        with self._lock:
            self._root = root

        def _al_cerrar():
            with self._lock:
                self._abierto = False
                self._root = None
            root.destroy()

        root.protocol("WM_DELETE_WINDOW", _al_cerrar)

        # Cabecera de estado en vivo
        cab = tk.Frame(root, bg=card, padx=14, pady=12)
        cab.pack(fill="x", padx=12, pady=(12, 8))

        tk.Label(
            cab,
            text="ONDAS v3 — Panel de Comandos de Voz",
            bg=card,
            fg=fg,
            font=("Segoe UI", 13, "bold"),
        ).pack(anchor="w")

        fila_est = tk.Frame(cab, bg=card)
        fila_est.pack(fill="x", pady=(6, 0))

        lbl_estado = tk.Label(fila_est, text="Estado: ...", bg=card, fg=verde, font=("Segoe UI", 10, "bold"))
        lbl_estado.pack(side="left")

        btn_accion = tk.Button(
            fila_est,
            text="Empezar a escribir",
            command=self.escuchar.toggle_escritura_panel,
            bg=acento,
            fg="white",
            activebackground="#7c3aed",
            activeforeground="white",
            relief="flat",
            padx=12,
            pady=4,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        )
        btn_accion.pack(side="right")

        lbl_ultimo = tk.Label(cab, text="Último comando: —", bg=card, fg=muted, font=("Segoe UI", 9))
        lbl_ultimo.pack(anchor="w", pady=(4, 0))

        lbl_movil = tk.Label(cab, text="Micro móvil: —", bg=card, fg="#38bdf8", font=("Consolas", 9))
        lbl_movil.pack(anchor="w", pady=(2, 0))

        # Bloque de comandos principales
        marco_pr = tk.Frame(root, bg=card, padx=14, pady=10)
        marco_pr.pack(fill="x", padx=12, pady=6)

        tk.Label(
            marco_pr,
            text="Comandos principales (frases separadas por comas)",
            bg=card,
            fg=fg,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        cmd_sec = CFG.parser["comandos"] if "comandos" in CFG.parser else {}
        campos_pr = [
            ("escribir", "Escribir texto", cmd_sec.get("abrir_micro", "escribir, escribe, dictar"), True, "Empieza a escribir en directo"),
            ("fin", "Terminar (fin)", cmd_sec.get("cerrar_micro", "fin, terminar, cerrar micro"), False, "Termina la escritura actual"),
            ("copiar", "Copiar", cmd_sec.get("copiar", "copiar, copia"), True, "Ctrl+C"),
            ("pegar", "Pegar", cmd_sec.get("pegar", "pegar, pega"), True, "Ctrl+V"),
            ("enter", "Enter", cmd_sec.get("enter", "enter, intro, enviar"), True, "Pulsa tecla Enter"),
            ("borrar", "Borrar palabra", cmd_sec.get("borrar", "borrar, borra, borrar palabra, deshacer"), True, "Borra la ultima palabra"),
            ("reproducir", "Reproducir voz", cmd_sec.get("reproducir", "reproducir, lee, leer, hablar"), True, "Lee la seleccion del raton"),
            ("parar_voz", "Parar voz", cmd_sec.get("parar_voz", "para, parar, calla, stop, detener"), True, "Detiene la reproduccion"),
            ("cambiar_ventana", "Cambiar ventana", cmd_sec.get("cambiar_ventana", "cambiar ventana, cambia ventana, otra ventana, siguiente ventana"), True, "Alt+Tab a otra ventana"),
        ]

        vars_chk = {}
        vars_txt = {}
        for clave, titulo, valor_ini, tiene_chk, desc in campos_pr:
            fila = tk.Frame(marco_pr, bg=card)
            fila.pack(fill="x", pady=3)

            if tiene_chk:
                v_chk = tk.BooleanVar(value=CFG.cmd_activos.get(clave, True))
                vars_chk[clave] = v_chk
                tk.Checkbutton(
                    fila,
                    variable=v_chk,
                    bg=card,
                    fg=fg,
                    selectcolor=bg,
                    activebackground=card,
                ).pack(side="left")
            else:
                tk.Label(fila, text=" ✔ ", bg=card, fg=verde, font=("Segoe UI", 9, "bold")).pack(side="left")

            tk.Label(fila, text=titulo, width=15, anchor="w", bg=card, fg=fg, font=("Segoe UI", 9, "bold")).pack(side="left")

            v_txt = tk.StringVar(value=valor_ini)
            vars_txt[clave] = v_txt
            tk.Entry(
                fila,
                textvariable=v_txt,
                bg=bg,
                fg=fg,
                insertbackground=fg,
                relief="flat",
                font=("Consolas", 9),
            ).pack(side="left", fill="x", expand=True, padx=(4, 8), ipady=3)

            tk.Label(fila, text=desc, width=25, anchor="w", bg=card, fg=muted, font=("Segoe UI", 8)).pack(side="right")

        # Bloque de comandos personalizados
        marco_ex = tk.Frame(root, bg=card, padx=14, pady=10)
        marco_ex.pack(fill="both", expand=True, padx=12, pady=6)

        tk.Label(
            marco_ex,
            text="Comandos personalizados (texto directo o atajos como ctrl+z, tab, borrar)",
            bg=card,
            fg=fg,
            font=("Segoe UI", 10, "bold"),
        ).pack(anchor="w", pady=(0, 6))

        extras_mem = [dict(x) for x in CFG.comandos_extra]

        lista_box = tk.Listbox(
            marco_ex,
            bg=bg,
            fg=fg,
            selectbackground=acento,
            relief="flat",
            height=5,
            font=("Consolas", 9),
        )
        lista_box.pack(fill="both", expand=True, pady=(0, 8))

        def _refrescar_lista():
            lista_box.delete(0, tk.END)
            for item in extras_mem:
                est = "ON" if item.get("activo", True) else "OFF"
                lista_box.insert(
                    tk.END,
                    f"[{est}] {item['nombre']} | frases: {item['frases_raw']} | {item['tipo']}: {item['valor']}",
                )

        _refrescar_lista()

        form = tk.Frame(marco_ex, bg=card)
        form.pack(fill="x")

        v_nom = tk.StringVar()
        v_fra = tk.StringVar()
        v_tip = tk.StringVar(value="texto")
        v_val = tk.StringVar()

        for eti, var, ancho in (
            ("Nombre", v_nom, 11),
            ("Frases (comas)", v_fra, 18),
            ("Valor", v_val, 18),
        ):
            col = tk.Frame(form, bg=card)
            col.pack(side="left", padx=(0, 6), fill="x", expand=True)
            tk.Label(col, text=eti, bg=card, fg=muted, font=("Segoe UI", 8)).pack(anchor="w")
            tk.Entry(col, textvariable=var, width=ancho, bg=bg, fg=fg, insertbackground=fg, relief="flat").pack(fill="x", ipady=3)

        col_t = tk.Frame(form, bg=card)
        col_t.pack(side="left", padx=(0, 6))
        tk.Label(col_t, text="Tipo", bg=card, fg=muted, font=("Segoe UI", 8)).pack(anchor="w")
        ttk.Combobox(col_t, textvariable=v_tip, values=("texto", "atajo"), width=8, state="readonly").pack()

        def _anadir_extra():
            nom = v_nom.get().strip()
            fra = v_fra.get().strip()
            val = v_val.get().strip()
            if not nom or not fra or not val:
                messagebox.showwarning("Faltan datos", "Rellena Nombre, Frases y Valor.", parent=root)
                return
            extras_mem.append({
                "nombre": nom,
                "frases_raw": fra,
                "tipo": v_tip.get().strip().lower(),
                "valor": val,
                "activo": True,
            })
            v_nom.set("")
            v_fra.set("")
            v_val.set("")
            _refrescar_lista()

        def _eliminar_extra():
            sel = lista_box.curselection()
            if sel:
                extras_mem.pop(sel[0])
                _refrescar_lista()

        btns_ex = tk.Frame(marco_ex, bg=card)
        btns_ex.pack(fill="x", pady=(6, 0))
        tk.Button(btns_ex, text="+ Añadir comando", command=_anadir_extra, bg="#334155", fg=fg, relief="flat", padx=10, pady=3, cursor="hand2").pack(side="left")
        tk.Button(btns_ex, text="Eliminar seleccionado", command=_eliminar_extra, bg="#334155", fg=fg, relief="flat", padx=10, pady=3, cursor="hand2").pack(side="left", padx=8)

        # Pie: guardar y aplicar en vivo
        pie = tk.Frame(root, bg=bg, padx=12, pady=10)
        pie.pack(fill="x")

        lbl_guardado = tk.Label(pie, text="", bg=bg, fg=verde, font=("Segoe UI", 9))
        lbl_guardado.pack(side="left")

        def _guardar_aplicar():
            activos_dict = {k: bool(v.get()) for k, v in vars_chk.items()}
            CFG.guardar_comandos(
                vars_txt["escribir"].get(),
                vars_txt["fin"].get(),
                vars_txt["copiar"].get(),
                vars_txt["pegar"].get(),
                vars_txt["enter"].get(),
                vars_txt["borrar"].get(),
                vars_txt["reproducir"].get(),
                vars_txt["parar_voz"].get(),
                vars_txt["cambiar_ventana"].get(),
                activos_dict,
                extras_mem,
            )
            registrar("CONFIG", f"Panel de Comandos guardado (escribir={CFG.cmd_abrir_micro}, fin={CFG.cmd_cerrar_micro}, extra={len(CFG.comandos_extra)})")
            lbl_guardado.config(text="✔ Guardado y aplicado en vivo")
            root.after(2500, lambda: lbl_guardado.config(text=""))

        tk.Button(
            pie,
            text="Guardar y aplicar",
            command=_guardar_aplicar,
            bg=verde,
            fg="#052e16",
            activebackground="#16a34a",
            relief="flat",
            padx=16,
            pady=6,
            font=("Segoe UI", 9, "bold"),
            cursor="hand2",
        ).pack(side="right")

        def _tick_estado():
            if not self._abierto:
                return
            est = self.escuchar.estado_actual()
            if est == "grabando" and self.escuchar.dictado_continuo:
                lbl_estado.config(text="ESCUCHAR > COMANDOS > ● ESCRIBIR (di 'fin' para volver a COMANDOS)", fg=rojo)
                btn_accion.config(text="Terminar escritura (fin)", bg=rojo, command=self.escuchar.toggle_escritura_panel)
            elif est == "guardia":
                lbl_estado.config(text="ESCUCHAR > ● COMANDOS > acciones ('escribir', 'copiar', 'pegar', 'salir')", fg=verde)
                btn_accion.config(text="Volver a ESCUCHAR", bg="#475569", command=self.escuchar.toggle_clic)
            elif est == "listo":
                lbl_estado.config(text="● ESCUCHAR > comandos > acciones (di 'escuchar' o pulsa para entrar)", fg="#38bdf8")
                btn_accion.config(text="Entrar a COMANDOS", bg=acento, command=self.escuchar.toggle_clic)
            elif est == "desactivado":
                lbl_estado.config(text="● DESACTIVADO", fg=muted)
                btn_accion.config(text="Activar micro", bg="#475569", command=self.escuchar.toggle_clic)
            else:
                lbl_estado.config(text=f"● {est.upper()}", fg="#38bdf8")
            lbl_ultimo.config(text=f"Último comando detectado: {self.escuchar.ultimo_comando_log}")
            if self.servidor_movil and self.servidor_movil.activo:
                nom_p, gan_p, vad_p, _ = self.escuchar.perfil_audio_actual()
                if self.escuchar.movil_conectado():
                    lbl_movil.config(text=f"Micro activo: [{nom_p}] (gan={gan_p}x, vad={vad_p}x) — {self.servidor_movil.url_actual()}", fg=verde)
                else:
                    lbl_movil.config(text=f"Micro activo: [{nom_p}] | Móvil en {self.servidor_movil.url_actual()}", fg="#38bdf8")
            else:
                lbl_movil.config(text="Micro móvil: desactivado (actívalo en el clic derecho del icono)", fg=muted)
            root.after(400, _tick_estado)

        _tick_estado()
        root.mainloop()


# =============================================================================
# Aplicacion de bandeja del sistema (2 iconos independientes)
# =============================================================================

class AppOndasTray:
    def __init__(self):
        self.iconos = GestorIconos()
        self.hwnd = None
        self.hablar = MotorHablar(self._notificar_actualizacion)
        self.escuchar = MotorEscuchar(self._notificar_actualizacion, motor_hablar=self.hablar)
        self.servidor_movil = ServidorMicroMovil(self.escuchar, puerto=CFG.puerto_movil)
        self.panel_comandos = PanelComandos(self.escuchar, servidor_movil=self.servidor_movil)
        self._wndproc = WNDPROC(self._procesar_mensaje)

    def _guardar_preferencias(self):
        CFG.guardar_preferencias(
            self.hablar.habilitado,
            self.hablar.volumen_pct,
            self.escuchar.habilitado,
            self.escuchar.ignorar_silencio,
            self.escuchar.filtros_auto,
            self.escuchar.comandos_voz,
            self.escuchar.auto_pegar_dictado,
            self.escuchar.modo_rapido,
            self.escuchar.escritura_directo,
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
        nid_e = self._nid(
            ID_ESCUCHAR, WM_ICONO_ESCUCHAR,
            f"escuchar_{self.escuchar.estado_actual()}",
            self.escuchar.tooltip_actual(),
        )
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid_e))

    def _actualizar_iconos(self):
        nid_e = self._nid(
            ID_ESCUCHAR, WM_ICONO_ESCUCHAR,
            f"escuchar_{self.escuchar.estado_actual()}",
            self.escuchar.tooltip_actual(),
        )
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid_e))

    def _quitar_iconos(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = ID_ESCUCHAR
        shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _mostrar_menu(self, cual="escuchar"):
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, CMD_PANEL_COMANDOS, "Panel de comandos...")
        eti_rep = "Parar reproduccion" if self.hablar.hablando else "Reproducir portapapeles"
        user32.AppendMenuW(menu, MF_STRING, CMD_REPRODUCIR_VOZ, eti_rep)

        sub_vol = user32.CreatePopupMenu()
        for cmd_id, pct, texto_item in NIVELES_VOLUMEN:
            flags = MF_STRING | (MF_CHECKED if self.hablar.volumen_pct == pct else 0)
            user32.AppendMenuW(sub_vol, flags, cmd_id, texto_item)
        user32.AppendMenuW(menu, MF_POPUP, sub_vol, f"Volumen reproduccion ({self.hablar.volumen_pct}%)")

        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)

        etiqueta = "Desactivar Escuchar" if self.escuchar.habilitado else "Activar Escuchar"
        user32.AppendMenuW(menu, MF_STRING, CMD_TOGGLE_ESCUCHAR, etiqueta)

        flags_cmd = MF_STRING | (MF_CHECKED if self.escuchar.comandos_voz else 0)
        user32.AppendMenuW(menu, flags_cmd, CMD_TOGGLE_COMANDOS_VOZ, "Comandos voz")

        flags_peg = MF_STRING | (MF_CHECKED if self.escuchar.auto_pegar_dictado else 0)
        user32.AppendMenuW(menu, flags_peg, CMD_TOGGLE_AUTO_PEGAR, "Auto-pegar al dictar")

        flags_rap = MF_STRING | (MF_CHECKED if self.escuchar.modo_rapido else 0)
        user32.AppendMenuW(menu, flags_rap, CMD_TOGGLE_MODO_RAPIDO, "Modo rapido (texto limpio)")

        flags_dir = MF_STRING | (MF_CHECKED if self.escuchar.escritura_directo else 0)
        user32.AppendMenuW(menu, flags_dir, CMD_TOGGLE_DIRECTO, "Escritura en directo")

        flags_fil = MF_STRING | (MF_CHECKED if self.escuchar.filtros_auto else 0)
        user32.AppendMenuW(menu, flags_fil, CMD_TOGGLE_FILTROS_AUTO, "Filtros auto")

        flags_sil = MF_STRING | (MF_CHECKED if self.escuchar.ignorar_silencio else 0)
        user32.AppendMenuW(menu, flags_sil, CMD_TOGGLE_IGNORAR_SILENCIO, "Ignorar Silencio")

        flags_mov = MF_STRING | (MF_CHECKED if self.servidor_movil.activo else 0)
        user32.AppendMenuW(menu, flags_mov, CMD_TOGGLE_MICRO_MOVIL, f"Micro movil ({self.servidor_movil.url_actual()})")

        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, CMD_CERRAR_AMBOS, "Cerrar ONDAS")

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
            elif cmd == CMD_TOGGLE_COMANDOS_VOZ:
                self.escuchar.alternar_comandos_voz()
                self._guardar_preferencias()
                registrar("CONFIG", f"comandos_voz={self.escuchar.comandos_voz}")
            elif cmd == CMD_TOGGLE_AUTO_PEGAR:
                self.escuchar.alternar_auto_pegar()
                self._guardar_preferencias()
                registrar("CONFIG", f"auto_pegar_dictado={self.escuchar.auto_pegar_dictado}")
            elif cmd == CMD_TOGGLE_MODO_RAPIDO:
                self.escuchar.alternar_modo_rapido()
                self._guardar_preferencias()
                registrar("CONFIG", f"modo_rapido={self.escuchar.modo_rapido}")
            elif cmd == CMD_TOGGLE_DIRECTO:
                self.escuchar.alternar_escritura_directo()
                self._guardar_preferencias()
                registrar("CONFIG", f"escritura_directo={self.escuchar.escritura_directo}")
            elif cmd == CMD_PANEL_COMANDOS:
                self.panel_comandos.abrir()
            elif cmd == CMD_REPRODUCIR_VOZ:
                self.hablar.habilitado = True
                self.hablar.toggle_clic()
            elif cmd == CMD_TOGGLE_MICRO_MOVIL:
                if self.servidor_movil.activo:
                    self.servidor_movil.detener()
                else:
                    self.servidor_movil.iniciar()
                if "movil" not in CFG.parser:
                    CFG.parser["movil"] = {}
                CFG.parser["movil"]["activo"] = "true" if self.servidor_movil.activo else "false"
                try:
                    with open(CFG.ruta, "w", encoding="utf-8") as fh:
                        CFG.parser.write(fh)
                except Exception:
                    pass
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
        registrar("SISTEMA", "Cierre de ONDAS v3 (Hablar y Escuchar)")
        self.servidor_movil.detener()
        self.panel_comandos.cerrar()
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
            f"Inicio de ONDAS v3 | hablar={self.hablar.habilitado}({self.hablar.volumen_pct}%) "
            f"escuchar={self.escuchar.habilitado} comandos_voz={self.escuchar.comandos_voz} "
            f"auto_pegar={self.escuchar.auto_pegar_dictado} modo_rapido={self.escuchar.modo_rapido} "
            f"directo={self.escuchar.escritura_directo} filtros_auto={self.escuchar.filtros_auto} "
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
        if CFG.micro_movil:
            self.servidor_movil.iniciar()
        self.escuchar.precargar_modelo_async()

        msg = wt.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))


if __name__ == "__main__":
    app = AppOndasTray()
    app.ejecutar()
