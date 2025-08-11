#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Gera o arquivo masks/exclude_polygon.npy (e .csv) no formato que o gerador usa.
- Aceita definir polígonos em FRAÇÕES (0..1) ou em PIXELS.
- Suporta múltiplos polígonos (separa com linha [nan, nan] automaticamente).
- Cria um PREVIEW em masks/exclude_preview.png para conferir o recorte.
"""
import os
import numpy as np
from PIL import Image, ImageDraw

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MASKS_DIR  = os.path.join(SCRIPT_DIR, "masks")
IMG_PATH   = os.path.join(SCRIPT_DIR, "images", "bk_beach_search.png")  # base para converter pixels->frações
os.makedirs(MASKS_DIR, exist_ok=True)

# =============================
# 1) DEFINA AQUI EM FRAÇÕES 0..1
#    (x_frac, y_frac) relativos ao tamanho da imagem base
# =============================
POLY1_FRAC = np.array([
    [0.60, 0.20],
    [0.75, 0.26],
    [0.74, 0.46],
    [0.61, 0.42],
], dtype=float)

# Adicione mais polígonos em frações se precisar:
# POLY2_FRAC = np.array([...], dtype=float)
POLYS_FRAC = [POLY1_FRAC]

# =============================
# 2) (opcional) DEFINA EM PIXELS
#    (x_px, y_px) no tamanho da imagem base
# =============================
USE_PIXELS = False  # mude para True se quiser usar a lista abaixo
POLY1_PX = np.array([
    # [x_px, y_px],
], dtype=float)
POLYS_PX = [POLY1_PX] if len(POLY1_PX) else []

# =============================
# utilitários
# =============================

def _ensure_image_size():
    if not os.path.exists(IMG_PATH):
        raise FileNotFoundError(f"Imagem base não encontrada: {IMG_PATH}")
    img = Image.open(IMG_PATH)
    return img.size  # (w, h)


def _px_to_frac(poly_px: np.ndarray, w: int, h: int) -> np.ndarray:
    return poly_px / np.array([w, h], dtype=float)


def _stack_with_nan(polys: list[np.ndarray]) -> np.ndarray:
    parts = []
    for i, p in enumerate(polys):
        if p.ndim != 2 or p.shape[1] != 2:
            raise ValueError(f"Polígono #{i} precisa ser Nx2, recebi {p.shape}.")
        parts.append(p.astype(float))
        if i < len(polys) - 1:
            parts.append(np.array([[np.nan, np.nan]], dtype=float))
    return np.vstack(parts) if parts else np.empty((0, 2), float)


def _save_preview(arr_frac: np.ndarray, out_png: str):
    # desenha contornos em vermelho sobre a base
    base = Image.open(IMG_PATH).convert("RGB").copy()
    w, h = base.size
    draw = ImageDraw.Draw(base, "RGBA")

    # separa por NaN e desenha cada polígono
    isn = np.any(~np.isfinite(arr_frac), axis=1) if len(arr_frac) else np.array([])
    parts = []
    if len(arr_frac):
        start = 0
        idxs = list(np.where(isn)[0]) + [len(arr_frac)]
        for stop in idxs:
            poly = arr_frac[start:stop]
            if len(poly) >= 3:
                pts = [(float(x*w), float(y*h)) for x, y in poly]
                draw.polygon(pts, outline=(255, 0, 0, 255))
                draw.line(pts + [pts[0]], fill=(255, 0, 0, 200), width=2)
            start = stop + 1
    base.save(out_png)


def main():
    w, h = _ensure_image_size()

    # monta lista final de polígonos em frações
    polys_frac = list(POLYS_FRAC)

    if USE_PIXELS and POLYS_PX:
        for P in POLYS_PX:
            if len(P):
                polys_frac.append(_px_to_frac(P, w, h))

    # empilha com separadores NaN e salva
    arr = _stack_with_nan(polys_frac)
    out_npy = os.path.join(MASKS_DIR, "exclude_polygon.npy")
    out_csv = os.path.join(MASKS_DIR, "exclude_polygon.csv")
    np.save(out_npy, arr)
    np.savetxt(out_csv, arr, delimiter=",", fmt="%.6f")

    # preview
    out_prev = os.path.join(MASKS_DIR, "exclude_preview.png")
    _save_preview(arr, out_prev)

    print("OK ->", os.path.abspath(out_npy))
    print("CSV ->", os.path.abspath(out_csv))
    print("Preview ->", os.path.abspath(out_prev))


if __name__ == "__main__":
    main()
