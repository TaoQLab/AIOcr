"""Render the application icon with Pillow, without any installed actions."""
from io import BytesIO
from pathlib import Path
from PIL import Image, ImageDraw

HERE = Path(__file__).resolve().parent
BLUE = "#4D6BFE"


def render_icon(path):
    size, supersample = 128, 4
    image = Image.new("RGBA", (size * supersample,) * 2)
    draw = ImageDraw.Draw(image)

    def line(points, width):
        scaled = [(x * supersample, y * supersample) for x, y in points]
        draw.line(scaled, fill=BLUE, width=width * supersample, joint="curve")
        radius = width * supersample / 2
        for x, y in scaled:
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=BLUE)

    for x, y, dx, dy in ((18, 18, 1, 1), (110, 18, -1, 1), (18, 110, 1, -1), (110, 110, -1, -1)):
        line([(x + 20 * dx, y), (x + 5 * dx, y), (x, y + 5 * dy), (x, y + 20 * dy)], 6)
    line([(76, 45), (51, 45), (68, 63), (51, 83), (76, 83)], 6)
    line([(92, 47), (92, 59)], 4)
    line([(86, 53), (98, 53)], 4)
    with BytesIO() as buffer:
        image.resize((size, size), Image.Resampling.LANCZOS).save(buffer, "PNG", optimize=True)
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(buffer.getvalue())
