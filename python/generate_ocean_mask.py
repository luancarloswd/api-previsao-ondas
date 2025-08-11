#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Corrige/refina a máscara de oceano para o mapa base.

Entrada:
  - images/bk_beach_search.png         (mapa base RGB)
  - masks/ocean_mask.png               (máscara atual, branco=oceano, preto=terra; pode estar invertida)
  - masks/roi_polygon.npy  (opcional)  (polígonos em frações [x_frac,y_frac] no intervalo 0..1; múltiplos polígonos
                                       podem ser separados por uma linha [nan, nan])
Saída:
  - masks/ocean_mask_fixed.png         (branco=oceano, preto=terra, já erodido e recortado)
  - masks/ocean_mask_fixed_preview.png (overlay para conferir)

Dependências: Pillow, numpy (sem SciPy)
"""
import os
import numpy as np
from PIL import Image

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
IMG_PATH   = os.path.join(SCRIPT_DIR, "images", "bk_beach_search.png")
MASK_PATH  = os.path.join(SCRIPT_DIR, "masks",  "ocean_mask.png")
ROI_PATH   = os.path.join(SCRIPT_DIR, "masks",  "roi_polygon.npy")
OUT_MASK   = os.path.join(SCRIPT_DIR, "masks",  "ocean_mask_fixed.png")
OUT_PREV   = os.path.join(SCRIPT_DIR, "masks",  "ocean_mask_fixed_preview.png")

# --- Parâmetros ajustáveis ---
# força afastar da costa (maior => mais longe da terra)
SMOOTH_3x3 = 6
INTERIOR_5x5 = 18
LAND_BUFFER_PX = 3    # pixels próximos à terra que serão removidos do oceano

# ROI padrão (se não existir roi_polygon.npy)
DEFAULT_ROI = np.array([
    [0.65, 0.00], [0.99, 0.00], [0.99, 1.00], [0.60, 1.00],
    [0.61, 0.85], [0.64, 0.70], [0.68, 0.62], [0.72, 0.55],
    [0.75, 0.48], [0.77, 0.40], [0.78, 0.33], [0.77, 0.25],
    [0.74, 0.18], [0.68, 0.12]
], dtype=float)


def neighbors_count(mask: np.ndarray, k: int) -> np.ndarray:
    """Conta vizinhos True numa janela kxk (inclui o centro)."""
    assert k % 2 == 1
    h, w = mask.shape
    pad = k // 2
    m = mask.astype(np.uint8)
    m = np.pad(m, pad, mode="edge")
    acc = np.zeros((h, w), dtype=np.int16)
    for dy in range(k):
        for dx in range(k):
            acc += m[dy:dy+h, dx:dx+w]
    return acc


def blueish_mask(img: np.ndarray) -> np.ndarray:
    r = img[..., 0].astype(np.int16)
    g = img[..., 1].astype(np.int16)
    b = img[..., 2].astype(np.int16)
    return (b > 70) & (b > g + 15) & (b > r + 15)


def load_roi(shape) -> np.ndarray:
    from matplotlib.path import Path as MplPath
    h, w = shape
    polys = []
    if os.path.exists(ROI_PATH):
        arr = np.load(ROI_PATH)
        if arr.ndim == 2 and arr.shape[1] == 2:
            # permite múltiplos polígonos separados por [nan,nan]
            isn = np.any(~np.isfinite(arr), axis=1)
            if isn.any():
                start = 0
                for i, flag in enumerate(isn):
                    if flag:
                        polys.append(arr[start:i])
                        start = i + 1
                if start < len(arr):
                    polys.append(arr[start:])
            else:
                polys.append(arr)
    if not polys:
        polys = [DEFAULT_ROI]

    xs = np.arange(w)
    ys = np.arange(h)
    grid_x, grid_y = np.meshgrid(xs, ys)
    pts = np.column_stack((grid_x.ravel(), grid_y.ravel()))

    union = np.zeros((h, w), dtype=bool)
    for frac in polys:
        if len(frac) < 3:
            continue
        poly = np.column_stack((frac[:, 0]*w, frac[:, 1]*h))
        path = MplPath(poly)
        inside = path.contains_points(pts)
        union |= inside.reshape(h, w)
    return union


def main():
    if not os.path.exists(IMG_PATH):
        raise FileNotFoundError(f"Imagem base não encontrada: {IMG_PATH}")
    if not os.path.exists(MASK_PATH):
        raise FileNotFoundError(f"Máscara não encontrada: {MASK_PATH}")

    img  = np.array(Image.open(IMG_PATH).convert("RGB"))
    rawm = Image.open(MASK_PATH).convert("L")
    if rawm.size != (img.shape[1], img.shape[0]):
        rawm = rawm.resize((img.shape[1], img.shape[0]), Image.NEAREST)
    mask = np.array(rawm) > 128   # True = oceano (esperado)

    # Auto-inversão se necessário
    blu = blueish_mask(img)
    agree, disagree = (mask & blu).sum(), (mask & ~blu).sum()
    if disagree > agree:
        mask = ~mask

    # Remover ruído e afastar da costa (erosões sem SciPy)
    n3 = neighbors_count(mask, 3)
    n5 = neighbors_count(mask, 5)
    mask = mask & (n3 >= SMOOTH_3x3) & (n5 >= INTERIOR_5x5)

    # Buffer anti‑costa: remove pixels de oceano próximos a qualquer pixel de terra
    land = ~mask
    if LAND_BUFFER_PX > 0:
        k = 2*LAND_BUFFER_PX + 1
        near_land = neighbors_count(land, k) > 0
        mask &= ~near_land

    # Reforça concordância cromática
    mask &= blu

    # Interseção com ROI (área vermelha)
    roi = load_roi(img.shape[:2])
    mask &= roi

    # Salvar saída (branco=oceano, preto=terra)
    out = np.zeros_like(mask, dtype=np.uint8)
    out[mask] = 255
    os.makedirs(os.path.dirname(OUT_MASK), exist_ok=True)
    Image.fromarray(out).save(OUT_MASK)

    # Preview
    overlay = img.copy().astype(np.float32)
    tint = np.array([0, 180, 200], dtype=np.float32)
    alpha = 0.35
    overlay[mask] = (1-alpha)*overlay[mask] + alpha*tint
    Image.fromarray(overlay.astype(np.uint8)).save(OUT_PREV)

    print("Máscara corrigida:", os.path.abspath(OUT_MASK))
    print("Preview:", os.path.abspath(OUT_PREV))


if __name__ == "__main__":
    main()
