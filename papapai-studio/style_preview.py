"""Small lossless PNG previews; leave original style images unchanged."""
from pathlib import Path
from functools import lru_cache
from io import BytesIO
from PIL import Image

def preview(path):
 p=Path(path);s=p.stat();return _preview(str(p),s.st_size,s.st_mtime_ns)

@lru_cache(maxsize=8)
def _preview(path,size,mtime):
 with Image.open(path) as src:
  im=src.convert('RGBA');im.thumbnail((768,768),Image.Resampling.LANCZOS)
  buf=BytesIO();im.save(buf,format='PNG');return buf.getvalue()