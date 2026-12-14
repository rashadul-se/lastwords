"""Image validation + compression. Re-encoding strips EXIF/metadata (privacy)."""
import base64
from io import BytesIO
from PIL import Image, ImageOps, UnidentifiedImageError


class ImageProcessor:
    _MAX_PIXELS = 40_000_000

    def __init__(self, max_mb: int = 8, full_side: int = 1024, thumb_side: int = 240):
        self.__max_bytes, self.__full, self.__thumb = max_mb * 1024 * 1024, full_side, thumb_side

    def process(self, raw: bytes) -> tuple[str, str]:
        """Returns (full_jpeg_b64, thumbnail_b64)."""
        if not raw or len(raw) > self.__max_bytes:
            raise ValueError("Image missing or too large")
        try:
            img = Image.open(BytesIO(raw))
            if img.width * img.height > self._MAX_PIXELS:
                raise ValueError("Image dimensions too large")
            img.load()
        except (UnidentifiedImageError, OSError):
            raise ValueError("File is not a valid image")
        img = ImageOps.exif_transpose(img).convert("RGB")
        return self.__encode(img, self.__full, 75), self.__encode(img, self.__thumb, 70)

    @staticmethod
    def __encode(img: Image.Image, side: int, quality: int) -> str:
        c = img.copy()
        c.thumbnail((side, side))
        buf = BytesIO()
        c.save(buf, "JPEG", quality=quality, optimize=True)
        return base64.b64encode(buf.getvalue()).decode()
