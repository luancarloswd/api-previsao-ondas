import numpy as np
from PIL import Image
import matplotlib.pyplot as plt
from matplotlib import animation
import random
import os

# =====================
# Parameters (tweakable)
# =====================
IMAGE_PATH = os.path.join('python', 'images', 'bk_beach_search.png')  # background image
N_ARROWS = 250  # number of arrows
FPS = 25
DURATION = 6  # seconds
BLUE_THRESHOLD = 100
BLUE_DOMINANCE = 10
STEP_SIZE = 1.5  # pixels per frame
ROTATION_SPEED = np.deg2rad(2) / FPS  # global rotation per frame (radians)
ANGLE_NOISE = np.deg2rad(5)  # random perturbation per frame (radians)

# Output files
GIF_OUT = 'ondas.gif'
MP4_OUT = 'ondas.mp4'


def load_image(path):
    """Load image and return as numpy array (RGB)."""
    img = Image.open(path).convert('RGB')
    return np.array(img)


def ocean_mask(img):
    """Return boolean mask where pixels are considered ocean.

    Criteria: blue channel dominant over red and green by BLUE_DOMINANCE
    and greater than BLUE_THRESHOLD.
    """
    r = img[..., 0].astype(np.int16)
    g = img[..., 1].astype(np.int16)
    b = img[..., 2].astype(np.int16)
    mask = (b > BLUE_THRESHOLD) & (b > g + BLUE_DOMINANCE) & (b > r + BLUE_DOMINANCE)
    return mask


def init_arrows(mask, n):
    """Initialize arrow positions within ocean mask."""
    ocean_coords = np.argwhere(mask)
    if len(ocean_coords) < n:
        raise ValueError('Not enough ocean pixels to place arrows.')
    indices = np.random.choice(len(ocean_coords), size=n, replace=False)
    positions = ocean_coords[indices]
    y, x = positions[:, 0].astype(float), positions[:, 1].astype(float)
    theta = np.random.uniform(0, 2 * np.pi, size=n)
    return x, y, theta


def animate():
    img = load_image(IMAGE_PATH)
    mask = ocean_mask(img)
    height, width = mask.shape

    # Initialize arrows
    x, y, theta = init_arrows(mask, N_ARROWS)

    # Colors: half blue, half yellow
    colors = np.array(['#1e88e5'] * (N_ARROWS // 2) + ['#fdd835'] * (N_ARROWS - N_ARROWS // 2))
    np.random.shuffle(colors)

    fig, ax = plt.subplots(figsize=(width / 100, height / 100), dpi=100)
    ax.imshow(img)
    ax.set_xlim(0, width)
    ax.set_ylim(height, 0)  # invert y-axis to match image coordinates
    ax.axis('off')

    u = np.cos(theta)
    v = np.sin(theta)
    quiv = ax.quiver(x, y, u, v, color=colors, scale=50, scale_units='xy', angles='xy', width=0.002)

    frames = int(DURATION * FPS)

    def update(frame):
        nonlocal x, y, theta
        # Update angles
        theta += ROTATION_SPEED + np.random.normal(0, ANGLE_NOISE, size=N_ARROWS)

        # Move positions
        x += STEP_SIZE * np.cos(theta)
        y += STEP_SIZE * np.sin(theta)

        # Reposition if out of ocean or bounds
        xi = np.clip(x.astype(int), 0, width - 1)
        yi = np.clip(y.astype(int), 0, height - 1)
        out = ~mask[yi, xi]
        n_out = np.count_nonzero(out)
        if n_out > 0:
            ocean_coords = np.argwhere(mask)
            new_pos = ocean_coords[np.random.choice(len(ocean_coords), size=n_out, replace=False)]
            y[out], x[out] = new_pos[:, 0], new_pos[:, 1]
            theta[out] = np.random.uniform(0, 2 * np.pi, size=n_out)

        quiv.set_offsets(np.c_[x, y])
        quiv.set_UVC(np.cos(theta), np.sin(theta))
        return quiv,

    ani = animation.FuncAnimation(fig, update, frames=frames, interval=1000/FPS, blit=True)

    # Save GIF
    gif_writer = animation.PillowWriter(fps=FPS)
    ani.save(GIF_OUT, writer=gif_writer)

    # Attempt to save MP4
    try:
        mp4_writer = animation.FFMpegWriter(fps=FPS)
        ani.save(MP4_OUT, writer=mp4_writer)
        mp4_path = os.path.abspath(MP4_OUT)
    except Exception:
        mp4_path = None

    plt.close(fig)

    # Print output paths
    print(f"GIF salvo em: {os.path.abspath(GIF_OUT)}")
    if mp4_path:
        print(f"MP4 salvo em: {mp4_path}")
    else:
        print("FFmpeg não disponível. MP4 não gerado.")


if __name__ == '__main__':
    animate()
