#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import numpy as np
from PIL import Image
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import animation
from matplotlib.path import Path as MplPath
from shutil import which

try:
    import imageio_ffmpeg
    _FFMPEG_BIN = imageio_ffmpeg.get_ffmpeg_exe()
    if _FFMPEG_BIN and os.path.exists(_FFMPEG_BIN):
        matplotlib.rcParams["animation.ffmpeg_path"] = _FFMPEG_BIN
except Exception:
    _FFMPEG_BIN = None

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.environ.get("OUTPUT_DIR", SCRIPT_DIR)
IMAGE_PATH = os.path.join(SCRIPT_DIR, "images", "bk_beach_search.png")
MASK_PATH = os.path.join(SCRIPT_DIR, "masks", "ocean_mask.png")
ROI_POLY_PATH = os.path.join(SCRIPT_DIR, "masks", "roi_polygon.npy")
EXCLUDE_POLY_PATH = os.path.join(SCRIPT_DIR, "masks", "exclude_polygon.npy")  # opcional (áreas a excluir)

# ---------------- Visual/Dinâmica ----------------
N_ARROWS = 600  # numero setas
FPS = 25
DURATION = 10
STEP_SIZE = 0.35
ROTATION_SPEED = np.deg2rad(0.8) / FPS
ANGLE_NOISE = np.deg2rad(2.5)
ARROW_PIXELS = 10.0  # flechas menores, mas visíveis
GRID_SPACING = 28  # espaçamento em px entre setas (grade fixa)
LAND_BUFFER_PX = 9      # buffer anti-costa (px): afasta setas da costa

# ---------------- Saídas ----------------
GIF_OUT = os.path.join(OUTPUT_DIR, "ondas.gif")
MP4_OUT = os.path.join(OUTPUT_DIR, "ondas.mp4")


def _has_ffmpeg() -> bool:
    if _FFMPEG_BIN and os.path.exists(_FFMPEG_BIN):
        return True
    return which("ffmpeg") is not None or which("avconv") is not None


def load_image(path: str) -> np.ndarray:
    if not os.path.exists(path):
        raise FileNotFoundError(f"Imagem não encontrada: '{path}'.")
    img = Image.open(path).convert("RGB")
    return np.array(img)


def _load_ocean_mask(img: np.ndarray) -> np.ndarray:
    if not os.path.exists(MASK_PATH):
        raise FileNotFoundError("Máscara de oceano não encontrada.")
    m = Image.open(MASK_PATH).convert("L")
    if m.size != (img.shape[1], img.shape[0]):
        m = m.resize((img.shape[1], img.shape[0]), Image.NEAREST)
    mask = (np.array(m) > 128)

    # Heurística de validação com base na cor do mapa (mar = azul dominante)
    r, g, b = img[..., 0].astype(np.int16), img[..., 1].astype(np.int16), img[..., 2].astype(np.int16)
    blueish = (b > 70) & (b > g + 15) & (b > r + 15)
    agree = (mask & blueish).sum()
    disagree = (mask & ~blueish).sum()
    if disagree > agree:
        mask = ~mask  # auto inverte, caso a máscara esteja trocada

    # "Erosão" leve para afastar das bordas da costa (sem scipy)
    def neighbors_count(binmask: np.ndarray, k: int) -> np.ndarray:
        assert k % 2 == 1
        h, w = binmask.shape
        pad = k // 2
        m = binmask.astype(np.uint8)
        m = np.pad(m, pad, mode="edge")
        acc = np.zeros((h, w), dtype=np.int16)
        for dy in range(k):
            for dx in range(k):
                acc += m[dy:dy+h, dx:dx+w]
        return acc

    # contrai um pouco o oceano para evitar vazamentos sobre a terra
    n3 = neighbors_count(mask, 3)
    n5 = neighbors_count(mask, 5)
    # aperta mais a máscara para não vazar sobre terra
    mask = mask & (n3 >= 7) & (n5 >= 22)

    # buffer anti-costa (duas passadas) para afastar mais da linha do litoral
    if LAND_BUFFER_PX > 0:
        k = 2 * LAND_BUFFER_PX + 1
        for _ in range(2):
            near_land = neighbors_count(~mask, k) > 0
            mask &= ~near_land

    # reforça a interseção com pixels azulados do mapa
    mask = mask & blueish
    return mask


def _load_polygon_file(path: str, default_poly: np.ndarray | None):
    """Carrega polígonos de path (npy/csv/txt/json). Aceita múltiplos polígonos
    separados por linhas [nan,nan]. Retorna lista de arrays Nx2.
    """
    polys: list[np.ndarray] = []
    if os.path.exists(path):
        arr = None
        # tenta .npy
        try:
            arr = np.load(path, allow_pickle=True)
            arr = np.asarray(arr, dtype=float)
        except Exception as e_npy:
            # tenta CSV/TXT
            try:
                arr = np.genfromtxt(path, delimiter=",")
                if arr.ndim == 1:
                    arr = arr.reshape(-1, 2)
            except Exception as e_csv:
                # tenta JSON
                try:
                    import json
                    with open(path, "r", encoding="utf-8") as f:
                        arr = np.array(json.load(f), dtype=float)
                except Exception as e_json:
                    print(f"Aviso: não consegui ler '{path}'. Usando polígono padrão. Erros: {e_npy} / {e_csv} / {e_json}")
                    arr = None
        if arr is not None and arr.ndim == 2 and arr.shape[1] == 2:
            isn = np.any(~np.isfinite(arr), axis=1)
            if isn.any():
                start = 0
                for i, flag in enumerate(isn):
                    if flag:
                        if i > start:
                            polys.append(arr[start:i])
                        start = i + 1
                if start < len(arr):
                    polys.append(arr[start:])
            else:
                polys.append(arr)
        elif arr is not None:
            print(f"Aviso: formato inválido em '{path}' (esperado Nx2). Usando padrão.")
    if not polys and default_poly is not None:
        polys = [default_poly]
    return polys

def _roi_polygon_mask(shape) -> np.ndarray:
    h, w = shape

        # Carrega arquivo externo; se não existir, usa padrão
    coast = np.array([
        [0.60, 0.00], [0.99, 0.00], [0.99, 1.00], [0.55, 1.00],
        [0.56, 0.85], [0.60, 0.70], [0.66, 0.62], [0.70, 0.55],
        [0.73, 0.48], [0.75, 0.40], [0.76, 0.33], [0.75, 0.25],
        [0.72, 0.18], [0.66, 0.12]
    ], dtype=float)
    north = np.array([
        [0.62, 0.00], [0.96, 0.00], [0.96, 0.12], [0.69, 0.14], [0.62, 0.06]
    ], dtype=float)
    south = np.array([
        [0.48, 0.78], [0.98, 0.75], [0.98, 0.99], [0.58, 0.99], [0.48, 0.90]
    ], dtype=float)
    default_union = [coast, north, south]
    # concatena padrão em um único array com separadores NaN para reuso do loader
    default_concat = np.vstack([
        coast, np.array([[np.nan, np.nan]]),
        north, np.array([[np.nan, np.nan]]),
        south
    ])
    polys = _load_polygon_file(ROI_POLY_PATH, default_concat)

    # Rasteriza a união dos polígonos
    xs = np.arange(w)
    ys = np.arange(h)
    grid_x, grid_y = np.meshgrid(xs, ys)
    pts = np.column_stack((grid_x.ravel(), grid_y.ravel()))
    union_mask = np.zeros((h, w), dtype=bool)
    for frac in polys:
        if len(frac) < 3:
            continue
        poly_px = np.column_stack((frac[:, 0] * w, frac[:, 1] * h))
        path = MplPath(poly_px)
        inside = path.contains_points(pts)
        union_mask |= inside.reshape(h, w)
    return union_mask

def _exclude_polygon_mask(shape) -> np.ndarray:
    """Máscara de exclusão (área do X amarelo).
    Lê `exclude_polygon.npy/csv/txt/json`. Se não houver, usa polígono padrão.
    """
    h, w = shape
    default_exc = np.array([[0.60, 0.20], [0.75, 0.26], [0.74, 0.46], [0.61, 0.42]], dtype=float)
    polys = _load_polygon_file(EXCLUDE_POLY_PATH, default_exc)

    xs = np.arange(w)
    ys = np.arange(h)
    grid_x, grid_y = np.meshgrid(xs, ys)
    pts = np.column_stack((grid_x.ravel(), grid_y.ravel()))
    mask = np.zeros((h, w), dtype=bool)
    for frac in polys:
        if len(frac) < 3:
            continue
        poly_px = np.column_stack((frac[:, 0] * w, frac[:, 1] * h))
        path = MplPath(poly_px)
        mask |= path.contains_points(pts).reshape(h, w)
    return mask


def valid_area_mask(img: np.ndarray) -> np.ndarray:
    ocean = _load_ocean_mask(img)
    roi = _roi_polygon_mask(img.shape[:2])
    excl = _exclude_polygon_mask(img.shape[:2])
    # Só oceano dentro da ROI, menos a área de exclusão (X amarelo)
    return ocean & roi & ~excl


def init_arrows(valid_mask: np.ndarray, n: int, spacing: int):
    """Gera uma GRADE fixa de posições (como na imagem de referência).
    Pega pontos da grade que caem em área válida; se houver mais que n, amostra n.
    """
    h, w = valid_mask.shape
    xs = np.arange(0, w, spacing)
    ys = np.arange(0, h, spacing)
    gx, gy = np.meshgrid(xs, ys)
    grid_pts = np.column_stack([gx.ravel(), gy.ravel()])

    # Mantém apenas pontos totalmente no interior da área válida (3x3 e 5x5 cheios)
    xi = grid_pts[:, 0].clip(0, w-1)
    yi = grid_pts[:, 1].clip(0, h-1)

    vm = valid_mask.astype(np.uint8)
    # interior 3x3
    m3 = np.pad(vm, 1, mode="edge")
    acc3 = np.zeros((h, w), dtype=np.int16)
    for dy in range(3):
        for dx in range(3):
            acc3 += m3[dy:dy+h, dx:dx+w]
    interior3 = (acc3 == 9)

    # interior 5x5
    m5 = np.pad(vm, 2, mode="edge")
    acc5 = np.zeros((h, w), dtype=np.int16)
    for dy in range(5):
        for dx in range(5):
            acc5 += m5[dy:dy+h, dx:dx+w]
    interior5 = (acc5 == 25)

    keep = valid_mask[yi, xi] & interior3[yi, xi] & interior5[yi, xi]
    pts = grid_pts[keep]

    if len(pts) == 0:
        raise ValueError("Grade não encontrou pixels válidos. Ajuste GRID_SPACING ou a máscara/ROI.")

    if len(pts) > n:
        idx = np.random.choice(len(pts), size=n, replace=False)
        pts = pts[idx]

    x = pts[:,0].astype(float)
    y = pts[:,1].astype(float)
    theta = np.random.uniform(0, 2*np.pi, size=len(pts))

    # Para reposicionamento eventual, guardamos todos os válidos
    coords = np.argwhere(valid_mask)
    return x, y, theta, coords


def animate():
    os.makedirs(OUTPUT_DIR, exist_ok=True)
    img = load_image(IMAGE_PATH)
    valid = valid_area_mask(img)
    h, w = valid.shape
    x, y, theta, valid_coords = init_arrows(valid, N_ARROWS, GRID_SPACING)
    # paleta: metade verde, metade amarela (como no print)
    COLORS = np.array(["#00E676"] * (len(x)//2) + ["#FFEB3B"] * (len(x) - len(x)//2))
    np.random.shuffle(COLORS)
    # sanity check para evitar figura com tamanho 0x0
    if valid.sum() == 0:
        raise ValueError("Sem pixels válidos na máscara/ROI. Verifique ocean_mask.png e roi_polygon.npy.")

    fig_w = max(1.0, float(w) / 100.0)
    fig_h = max(1.0, float(h) / 100.0)
    # Cria a figura sem moldura e elimina qualquer plano de fundo branco. Ao passar
    # frameon=False o matplotlib não desenha uma borda branca ao redor da
    # subplot. Também removemos a face (patch) da figura e ajustamos o
    # subplot para ocupar 100% do espaço disponível. Isso ajuda a evitar
    # qualquer faixa branca ao redor do conteúdo renderizado.
    fig, ax = plt.subplots(figsize=(fig_w, fig_h), dpi=100, frameon=False)
    fig.patch.set_alpha(0)  # fundo totalmente transparente
    # Remove margens e preenche toda a figura
    fig.subplots_adjust(0, 0, 1, 1)
    ax.set_position([0, 0, 1, 1])
    # Mostra a imagem de fundo e ajusta eixos para alinhar com o tamanho real
    ax.imshow(img)
    ax.set_xlim(0, w)
    ax.set_ylim(h, 0)
    # Remove eixos, ticks e margens da subplot
    ax.set_axis_off()
    ax.margins(0)
    for spine in ax.spines.values():
        spine.set_visible(False)
    u = ARROW_PIXELS * np.cos(theta)
    v = ARROW_PIXELS * np.sin(theta)
    quiv = ax.quiver(
        x, y, u, v,
        color=COLORS,
        scale_units='xy', scale=1.0,
        angles='xy',
        width=0.004,
        pivot='tail',
        headwidth=4, headlength=6, headaxislength=4,
        alpha=0.90,
    )
    frames = int(DURATION * FPS)

    def update(_):
        nonlocal x, y, theta
        theta += ROTATION_SPEED + np.random.normal(0, ANGLE_NOISE, size=theta.shape[0])
        # deslocamento real (as flechas se movem)
        x += STEP_SIZE * np.cos(theta)
        y += STEP_SIZE * np.sin(theta)
        xi = np.clip(x.astype(int), 0, w - 1)
        yi = np.clip(y.astype(int), 0, h - 1)
        out = ~valid[yi, xi]
        if np.any(out):
            need = out.sum()
            new_pos = valid_coords[np.random.choice(len(valid_coords), size=need, replace=True)]
            y[out], x[out] = new_pos[:, 0], new_pos[:, 1]
            theta[out] = np.random.uniform(0, 2 * np.pi, size=need)
        quiv.set_offsets(np.c_[x, y])
        quiv.set_UVC(ARROW_PIXELS * np.cos(theta), ARROW_PIXELS * np.sin(theta))
        return quiv,

    ani = animation.FuncAnimation(
        fig, update,
        frames=frames, interval=1000 / FPS,
        blit=False, repeat=False,
    )

    try:
        gif_writer = animation.PillowWriter(fps=FPS)
        # Salva o GIF sem bordas: "tight" remove espaços em branco, pad_inches=0
        # garante sem padding adicional, e transparente=True preserva transparência
        ani.save(
            GIF_OUT,
            writer=gif_writer,
            savefig_kwargs={
                "bbox_inches": "tight",
                "pad_inches": 0,
                "transparent": True,
            },
        )
        print(f"GIF salvo em: {os.path.abspath(GIF_OUT)}")
    except Exception as e:
        print(f"Falha ao salvar GIF: {e}")

    if _has_ffmpeg():
        try:
            mp4_writer = animation.FFMpegWriter(
                fps=FPS, codec='libx264', bitrate=2200,
                extra_args=['-pix_fmt', 'yuv420p'],
            )
            # Salva o MP4 com os mesmos ajustes de corte (transparência não faz efeito
            # em vídeos, mas o bbox/tight remove espaços em branco). pad_inches=0
            ani.save(
                MP4_OUT,
                writer=mp4_writer,
                savefig_kwargs={
                    "bbox_inches": "tight",
                    "pad_inches": 0,
                },
            )
            print(f"MP4 salvo em: {os.path.abspath(MP4_OUT)}")
        except Exception as e:
            print(f"FFmpeg encontrado, mas falhou ao gerar MP4: {e}")
    else:
        print('FFmpeg não disponível. MP4 não gerado.')
    plt.close(fig)

if __name__ == '__main__':
    animate()
