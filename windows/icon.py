"""Create the multiresolution book icon used for Setup and the Start menu."""
from PIL import Image, ImageDraw

icon = Image.new("RGBA", (256, 256))
draw = ImageDraw.Draw(icon)
draw.rounded_rectangle((0, 0, 255, 255), radius=54, fill="#00685e")
draw.polygon([(37, 59), (102, 59), (121, 72), (121, 208), (102, 195), (37, 195)], fill="white")
draw.polygon([(135, 72), (154, 59), (219, 59), (219, 195), (154, 195), (135, 208)], fill="#b9f4dc")
draw.polygon([(175, 59), (197, 59), (197, 119), (186, 108), (175, 119)], fill="#00685e")
icon.save("bundle/book.ico", sizes=[(i, i) for i in (16, 24, 32, 48, 64, 128, 256)])
