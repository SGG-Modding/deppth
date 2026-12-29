from abc import ABC, abstractmethod
import math
import os
import json
import sys
from .utils import requires, BytesIO as _BytesIO, FileIO as _FileIO

try: import PIL.Image
except ImportError: pass

_entry_types = {}                   # Stores a mapping of known entry types from their byte codes

def get_unique_export_path(path):
    """
    Returns a unique file path by appending a number before the file extension if the path already exists.
    For example, if 'file.txt' exists, returns 'file_1.txt', 'file_2.txt', etc.
    """
    if not os.path.exists(path):
        return path

    directory, filename = os.path.split(path)
    if filename.lower().endswith('.lut.png'):
        name, ext = filename[:-8], filename[-8:]
    else:
        name, ext = os.path.splitext(filename)
    counter = 1
    while True:
        new_filename = f"{name}_{counter}{ext}"
        new_path = os.path.join(directory, new_filename)
        if not os.path.exists(new_path):
            return new_path
        counter += 1

def get_entry(b, stream, is_manifest=False):
  return _entry_types[b](stream, isManifest=is_manifest)

def import_entry(filename):
  lower_fn = filename.lower()
  if lower_fn.endswith(".atlas.json"):
    entry = AtlasEntry()
    entry.import_file(filename)
    return entry
  elif lower_fn.endswith(".lut.png") or lower_fn.endswith(".cube"):
    entry = Texture3DEntry()
    entry.import_file(filename)
    return entry
  elif lower_fn.endswith(".png"):
    entry = TextureEntry()
    entry.import_file(filename)
    return entry
  return None


def _build_xnb_v6(inner_data):
    dataio = _BytesIO()
    dataio.write(b'XNBw')
    dataio.write(b'\x06')
    dataio.write(b'\x00')
    dataio.write_int(len(inner_data) + 10, 'little')
    dataio.write(inner_data)
    return dataio.getvalue()


def _parse_xnb_v6_or_v5_header(data):
    """Parse XNB header and return (xnbversion, dataio_positioned_at_payload_header)."""
    if len(data) < 10:
        raise ValueError('Truncated XNB header')
    dataio = _BytesIO(data)
    magic = dataio.read(4)
    if magic != b'XNBw':
        raise ValueError(f'Invalid XNB magic: {magic!r}')
    xnbversion = ord(dataio.read(1))
    if xnbversion not in (5, 6):
        raise ValueError(f'Invalid XNB Version: {xnbversion}')
    flags = dataio.read(1)
    if flags != b'\x00':
        raise NotImplementedError(f'Cannot export compressed XNB data. Flags: {flags}')
    dataio.read(4)  # file length
    if xnbversion == 5:
        try:
            num = dataio.read_7bit_encoded_int()
            if num < 0 or num > len(data) - dataio.tell():
                raise ValueError('Invalid XNB v5 type reader count')
            for _ in range(num):
                name_len = dataio.read_7bit_encoded_int()
                if name_len < 0 or name_len > len(data) - dataio.tell():
                    raise EOFError()
                if len(dataio.read(name_len)) != name_len:
                    raise EOFError()
                if len(dataio.read(4)) != 4:
                    raise EOFError()
            dataio.read_7bit_encoded_int()
            dataio.read_7bit_encoded_int()
        except (TypeError, EOFError):
            raise ValueError('Truncated XNB v5 header')
    return xnbversion, dataio

def entry(typeName, typeCode):
  """Decorates a subclass of EntryBase to register its name and byte code.
  
  This makes the class discoverable by the entry reading code to find the 
  correct subclass to read the entry's data from the stream.
  """
  def decorate_entry(cls):
    cls.typeName = typeName
    cls.typeCode = typeCode
    if typeCode:
      _entry_types[typeCode] = cls
    return cls
  return decorate_entry

class EntryBase(ABC):
  """Base class for package entries.

  When reading entries from packages, each one should be
  an instance of a subclass of this class.
  """
  _typeName = 'base'
  _typeCode = b'x\00'

  def __init__(self, stream=None, isManifest=False, version=7):
    """Creates an instance of an entry.

    If the stream parameter is provided, this constructor will
    immediately call read_from to initialize its contents from
    data read from that stream.

    If the current package being loaded is a manifest, isManifest
    should be set to True. There is a small amount of logic that
    depends on this.

    The version parameter should be the version number of the
    containing package. Packages for Hades are currently version 7.
    Packages for Transistor and Pyre are version 5.
    """
    self.name = ""  # Generally this should be set by subclasses
    self.manifest_entry = None
    if stream is not None:
      self.read_from(stream, isManifest, version)

  @abstractmethod
  def read_from(self, stream, isManifest=False, version=7):
    """Initializes the entry by unpacking data from a stream.
    
    This method is called whenever a PackageReader is reading an
    entry, just after the entry type byte has been read. The format
    of the data after the entry type byte depends on the entry type.
    Subclasses of EntryBase override this method to correctly read
    the following bytes.
    """
    pass
  
  @abstractmethod
  def write_to(self, stream):
    """Pack the entry, writing it to a stream.
    
    This method is called whenever a PackageWriter is writing an entry,
    just after the entry type byte has been written. The format of the
    data depends on the entry type. Subclasses of EntryBase override
    this method to write the right bytes.
    """
    pass

  def display_name(self):
    """A display name for the entry in e.g. command-line interfaces."""
    dispname = self.name
    return f'{self.entry_type()}: {dispname}'

  def short_name(self):
    return os.path.basename(self.name)

  def entry_type(self):
    """Returns the type of entry this is as a human-readable string."""
    return self._typeName

  def export_file(self, path):
    """Exports this entry to a file.

    The extension of the path determines how the entry will be exported.
    All entries support exporting to a .entry file, which will contain the raw
    binary representation of the entry within an uncompressed package.

    Subclasses may override the _export function to allow exporting to other
    formats.
    """
    if not self._export(path):
      raise NotImplementedError(f'Unable to export file to this format: {path}')

  def extract(self, target, **kwargs):
    """Extracts this entry from the package to the target directory.

    This exports the asset as export_file might, but doesn't give the user choice
    as to how that export is performed. This function is expected to create
    one or more files in the directory given by target based on the name and
    type of the entry.

    If not overridden, this function will export a binary representation of the
    entry to a .entry file.
    """
    self._export(self._extraction_path(target) + '.entry')

  def import_file(self, path):
    """Imports this entry from a file.

    The extension of the path determines how the entry will be imported.
    All entries support importing from a .entry file, which should contain the raw
    binary representation of the entry within an uncompressed package.

    Subclasses may override the _import function to allow importing from other
    formats.
    """
    if not self._import(path):
      raise NotImplementedError(f'Unable to import file of this format: {path}')

  def _export(self, path):
    # If the extension isn't .entry, then we're out of ideas on how to export
    if os.path.splitext(path)[1].lower() != '.entry':
      return False

    with _FileIO(path, 'wb') as f:
      f.write(self._typeCode)     # Write the type code byte
      self.write_to(f)            # Then write byte data for the entry
    return True

  def _import(self, path):
    # If the extension isn't .entry, then we're out of ideas on how to import
    if os.path.splitext(path)[1].lower() != '.entry':
      return False

    with _FileIO(path, 'rb') as f:
      f.read(1)                   # Skip the entry code byte (we already knew it)
      self.read_from(f)           # Read the remaining bytes
    return True

  def _extraction_path(self, target):
    initial_path = os.path.join(target, os.path.basename(self.name))
    return get_unique_export_path(initial_path)


class XNBAssetEntryBase(EntryBase):
  """Represents a wrapped XNB asset in a package.
  
  Both Texture2D and Texture3D entries are encoded into packages in the
  same way, so this class exists to provide logic common to both.

  Entries inheriting from this class support importing from and exporting
  to .xnb files, which can be generated by other tools, such as MonoGame
  Pipeline.
  """
  def read_from(self, stream, isManifest=False, version=7):
    self.name = stream.read_string()
    self.size = stream.read_int()
    self.data = stream.read(self.size)

  def write_to(self, stream):
    stream.write_string(self.name)
    stream.write_int(self.size)
    stream.write(self.data)

  def display_name(self):
    dispname = os.path.basename(self.name)
    return f'{self.entry_type()}: {dispname}'

  def extract(self, target, **kwargs):
    self._export(self._extraction_path(target) + '.xnb')

  def _export(self, path):
    if not path.lower().endswith('.xnb'):
      return super()._export(path)
    
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)

    with open(path, 'wb') as f:
      f.write(self.data)

    return True

  def _import(self, path):
    if not path.lower().endswith('.xnb'):
      return super()._import(path)

    with open(path, 'rb') as f:
      self.data = f.read()
    self.size = len(self.data)

    return True

  def _extraction_path(self, target):
    initial_path = os.path.join(target, 'textures', os.path.basename(self.name))
    return get_unique_export_path(initial_path)


@entry('texture', b'\xAD')
class TextureEntry(XNBAssetEntryBase):
  """Represents a 2D Texture asset.

  Texture entries comprise a majority of packages' contents. These entries
  are compiled spritesheets which are paired with an Atlas file in the
  package's manifest to identify the various sprites contained within.

  These entries can be exported to and imported from various image formats,
  but doing so requires the pillow/PIL module.
  """

  def __init__(self, *args, mip_count = 1, **kwargs):
    super().__init__(*args, **kwargs)
    self.mip_count = mip_count

  def extract(self, target, **kwargs):
    if 'subtextures' in kwargs and kwargs['subtextures']:
      include_mip = kwargs.get("include_mip", False)
      self._export_subtextures(os.path.join(target, 'textures'), include_mip)
    else:
      os.makedirs(os.path.join(target, 'textures', 'atlases'), exist_ok=True)
      self._export(self._extraction_path(target) + '.png')

  @requires('PIL.Image')
  def _export(self, path):
    # If the user didn't ask for a supported image format, then don't export
    if os.path.splitext(path)[1] not in ['.png', '.jpg', '.bmp']:
      return super()._export(path)

    self._get_image().save(path)
    return True

  @requires('PIL.Image')
  def _get_image(self):
    dataio = _BytesIO(self.data)

    # The first four bytes should be b'XNBw'
    dataio.seek(4)
    
    # The next byte is the XNB Version number, which should be 5 or 6
    xnbversion = ord(dataio.read(1))
    if not xnbversion in [5, 6]:
      raise ValueError(f'Invalid XNB Version: {xnbversion}')
    
    # The next byte represents some flags, which we ignore, possibly at our peril. 
    # If the flags aren't 0, bail. The data could be compressed
    flags = dataio.read(1)
    if flags != b'\x00':
      raise NotImplementedError(f'Cannot export compressed XNB data. Flags: {flags}')
    
    # The next four bytes are the file length, but we don't actually use this right now
    dataio.read(4)

    # For version 5 XNB's, there's some extra nonsense we can just skip past
    if (xnbversion == 5):
      num = dataio.read_7bit_encoded_int()
      for _ in range(0, num):
        dataio.read_string()
        dataio.read_int('little')
      dataio.read_7bit_encoded_int()
      dataio.read_7bit_encoded_int()

    imgformat = dataio.read_int('little')
    self.imgsize = (dataio.read_int('little'), dataio.read_int('little'))
    dataio.read_int('little')  # mip level, it should always be 1
    numbytes = dataio.read_int('little')
    imgbytes = dataio.read(numbytes)
    if imgformat == 0:
      image = PIL.Image.frombytes('RGBA', self.imgsize, imgbytes, 'raw', 'BGRA')
    elif imgformat == 6:
      image = PIL.Image.frombytes('RGBA', self.imgsize, imgbytes, 'bcn', (3,))
    elif imgformat == 12:
      image = PIL.Image.frombytes('RGBA', self.imgsize, imgbytes, 'raw', ('A',))
    elif imgformat == 28:
      image = PIL.Image.frombytes('RGBA', self.imgsize, imgbytes, 'bcn', (7,))
    elif imgformat == 27:
      image = PIL.Image.frombytes('LA', self.imgsize, imgbytes)
    else:
      raise Exception(f'Unsupported image format {imgformat}')
    return image
  
  @requires('PIL.Image')
  def _import_image_data(self, path):
    if os.path.splitext(path)[1] == '.DDS':
      xnb_inner_data = self._create_inner_xnb_dds(path)
    else:
      image = PIL.Image.open(path)
      xnb_inner_data = self._create_inner_xnb(image)

    dataio = _BytesIO()

    # Write the XNB 'magic' header
    dataio.write(bytes('XNBw', 'ascii'))

    # Write the XNB version number, which for now is always 6
    dataio.write(b'\x06')

    # Write a hard-coded 0 for flags
    dataio.write(b'\x00')

    # Write the file size (inner length plus 10 for the header)
    dataio.write_int(len(xnb_inner_data) + 10, 'little')

    # Write the payload
    dataio.write(xnb_inner_data)

    self.data = dataio.getvalue()
    self.size = len(self.data)
  
  @requires('PIL.Image')
  def _create_inner_xnb(self, image):
    dataio = _BytesIO()
    dataio.write_int(0, 'little') # Format for now is always 0
    dataio.write_int(image.width, 'little')
    dataio.write_int(image.height, 'little')
    dataio.write_int(1, 'little')
    imgbytes = image.convert('RGBA').tobytes('raw', 'BGRA', 0, 1)
    dataio.write_int(len(imgbytes), 'little')
    dataio.write(imgbytes)
    return dataio.getvalue()

  @requires('PIL.Image')
  def _create_inner_xnb_dds(self, path):
    dataio = _BytesIO()
    width, height = PIL.Image.open(path).size
    dataio.write_int(28, 'little') # 28 = BC7
    dataio.write_int(width, 'little')
    dataio.write_int(height, 'little')
    dataio.write_int(self.mip_count, 'little')
    with open(path, 'rb') as f:
      f.read(148)  # DDS file header is 128 bytes
      imgbytes = f.read()
    dataio.write_int(len(imgbytes), 'little')
    dataio.write(imgbytes)
    return dataio.getvalue()

  def import_file(self, path):
    # If the user didn't give a supported image format, don't import here
    if os.path.splitext(path)[1] not in ['.png', '.jpg', '.bmp', '.DDS']:
      return super()._import(path)
      
    self._import_image_data(path)

  def _unpack(self, path):
    # Make a directory to hold the contents
    subpath = self.name.replace('\\', '/')
    fullpath = os.path.join(path, subpath)
    os.makedirs(fullpath, exist_ok=True)

    self._export_subtextures(fullpath)

  def _export_subatlas_manifest(self, subatlas, subtexture_path):
    subatlas_manifest_path = os.path.splitext(subtexture_path)[0] + ".json"
    with open(subatlas_manifest_path, 'w') as f:
      json.dump(subatlas, f)

  @requires('PIL.Image')
  def _export_subtextures(self, target, include_mip=False):
    # First, get the image out of the entry data
    image = self._get_image()
    atlas = self.manifest_entry
    for subatlas in atlas.subAtlases:
      if not subatlas.get("isMip", False) or include_mip:
        rect = subatlas['rect']
        box = (
          rect['x'],
          rect['y'],
          rect['x']+rect['width'],
          rect['y']+rect['height']
        )
        subimage = image.crop(box)
        subtexture = self._get_original_image(subimage, subatlas['originalSize'], subatlas['topLeft'], subatlas['scaleRatio'])
        subatlas_path = subatlas['name'].replace('\\', '/')
        subatlasdir, subatlasfile = os.path.split(subatlas_path)
        os.makedirs(os.path.join(target, subatlasdir), exist_ok=True)
        subtexture_path = get_unique_export_path(os.path.join(target, subatlasdir, f'{subatlasfile}.png'))
        subtexture.save(subtexture_path)
        self._export_subatlas_manifest(subatlas, subtexture_path)

  def _get_original_image(self, image, original_size, top_left, scale_ratio):
    canvas_width = round(original_size['x']/scale_ratio['x'])
    canvas_height = round(original_size['y']/scale_ratio['y'])
    canvas = PIL.Image.new("RGBA", (canvas_width, canvas_height))
    canvas.paste(image, (top_left['x'], top_left['y']))
    return canvas

  def _extraction_path(self, target):
    initial_path = os.path.join(target, 'textures', 'atlases', os.path.basename(self.name))
    return get_unique_export_path(initial_path)


@entry('texture3d', b'\xAA')
class Texture3DEntry(XNBAssetEntryBase):
  """Represents a 3D Texture asset (e.g., color-grading LUTs).

  Hades II stores 32x32x32 and 16x16x16 BGRA XNB v6 Texture3D LUTs in Fx.pkg.
  Supports exporting/importing as raw .xnb/.entry, horizontal strip RGBA PNG
  ((W*D) x H), or Adobe .cube 3D LUT text files.
  """
  def extract(self, target, **kwargs):
    lut_format = kwargs.get('lut_format', 'png')
    if not isinstance(lut_format, str) or lut_format.lower() not in ('xnb', 'png', 'cube'):
      raise ValueError(f'Unsupported lut_format: {lut_format!r} (expected xnb, png, or cube)')
    lut_format = lut_format.lower()
    if lut_format == 'png':
      ext = '.lut.png'
    elif lut_format == 'cube':
      ext = '.cube'
    else:
      ext = '.xnb'
    out_path = get_unique_export_path(os.path.join(target, 'textures', '3d', os.path.basename(self.name) + ext))
    # Default 'png' falls back to raw .xnb on unusual 0xAA entries; explicit 'cube' still raises.
    if lut_format == 'png':
      try:
        self._export(out_path)
      except (ValueError, NotImplementedError) as exc:
        print(f'Warning: failed to export Texture3D {self.name!r} as .lut.png ({exc}); falling back to .xnb', file=sys.stderr)
        fallback_path = get_unique_export_path(os.path.join(target, 'textures', '3d', os.path.basename(self.name) + '.xnb'))
        self._export(fallback_path)
    else:
      self._export(out_path)

  def _parse_xnb_texture3d(self):
    _, dataio = _parse_xnb_v6_or_v5_header(self.data)
    imgformat = dataio.read_int('little')
    width = dataio.read_int('little')
    height = dataio.read_int('little')
    depth = dataio.read_int('little')
    numbytes = dataio.read_int('little')
    if imgformat != 0:
      raise NotImplementedError(f'Unsupported Texture3D surface format: {imgformat} (only BGRA format 0 is supported)')
    if width <= 0 or height <= 0 or depth <= 0:
      raise ValueError(f'Invalid Texture3D dimensions: {width}x{height}x{depth}')
    expected = width * height * depth * 4
    if numbytes < 0 or numbytes != expected:
      raise ValueError(f'Texture3D payload length mismatch: header declares {numbytes}, expected {expected}')
    imgbytes = dataio.read(numbytes)
    if len(imgbytes) != expected:
      raise ValueError(f'Texture3D payload size mismatch: expected {expected}, got {len(imgbytes)}')
    return imgformat, width, height, depth, imgbytes

  @requires('PIL.Image')
  def _export_lut_png(self, path):
    _, width, height, depth, imgbytes = self._parse_xnb_texture3d()
    strip = PIL.Image.new('RGBA', (width * depth, height))
    slice_bytes_len = width * height * 4
    for z in range(depth):
      offset = z * slice_bytes_len
      slice_img = PIL.Image.frombytes('RGBA', (width, height), imgbytes[offset:offset + slice_bytes_len], 'raw', 'BGRA')
      strip.paste(slice_img, (z * width, 0))
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    strip.save(path, format='PNG')
    return True

  def _export_cube(self, path):
    _, width, height, depth, imgbytes = self._parse_xnb_texture3d()
    if not (width == height == depth):
      raise ValueError(f'.cube export requires a cubic LUT, got {width}x{height}x{depth}')
    title = os.path.basename(self.name).replace('\r', ' ').replace('\n', ' ').replace('"', "'")
    lines = [
      '# Exported by deppth2',
      f'TITLE "{title}"',
      f'LUT_3D_SIZE {width}',
      'DOMAIN_MIN 0.0 0.0 0.0',
      'DOMAIN_MAX 1.0 1.0 1.0',
    ]
    for i in range(0, len(imgbytes), 4):
      b, g, r, _a = imgbytes[i], imgbytes[i + 1], imgbytes[i + 2], imgbytes[i + 3]
      lines.append(f'{r / 255.0:.6f} {g / 255.0:.6f} {b / 255.0:.6f}')
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'w', encoding='utf-8') as f:
      f.write('\n'.join(lines) + '\n')
    return True

  def _export(self, path):
    path_lower = path.lower()
    if path_lower.endswith('.png'):
      return self._export_lut_png(path)
    elif path_lower.endswith('.cube'):
      return self._export_cube(path)
    return super()._export(path)

  def _build_texture3d_xnb(self, width, height, depth, imgbytes):
    inner = _BytesIO()
    inner.write_int(0, 'little')  # BGRA
    inner.write_int(width, 'little')
    inner.write_int(height, 'little')
    inner.write_int(depth, 'little')
    inner.write_int(len(imgbytes), 'little')
    inner.write(imgbytes)
    self.data = _build_xnb_v6(inner.getvalue())
    self.size = len(self.data)

  @requires('PIL.Image')
  def _import_lut_png(self, path, width=None, depth=None):
    with PIL.Image.open(path) as img:
      if img.width <= 0 or img.height <= 0:
        raise ValueError(f'Invalid LUT PNG dimensions: {img.width}x{img.height}')
      if width is not None and (not isinstance(width, int) or isinstance(width, bool) or width <= 0):
        raise ValueError(f'Invalid LUT slice width: {width}')
      if depth is not None and (not isinstance(depth, int) or isinstance(depth, bool) or depth <= 0):
        raise ValueError(f'Invalid LUT depth: {depth}')
      rgba = img.convert('RGBA')
      strip_w, height = rgba.size
      if width is None:
        width = height
      if depth is None:
        if strip_w % width != 0 or strip_w < width:
          raise ValueError(f'LUT strip width {strip_w} is not a positive multiple of slice width {width}')
        depth = strip_w // width
      if strip_w != width * depth:
        raise ValueError(f'LUT strip width {strip_w} does not match width*depth ({width}*{depth})')
      chunks = []
      for z in range(depth):
        slice_img = rgba.crop((z * width, 0, (z + 1) * width, height))
        chunks.append(slice_img.tobytes('raw', 'BGRA', 0, 1))
    self._build_texture3d_xnb(width, height, depth, b''.join(chunks))
    return True

  def _import_cube(self, path):
    size = None
    voxels = bytearray()
    with open(path, 'r', encoding='utf-8-sig') as f:
      for raw_line in f:
        line = raw_line.strip()
        if not line or line.startswith('#'):
          continue
        parts = line.split()
        key = parts[0].upper()
        if key == 'TITLE':
          continue
        if key == 'LUT_3D_SIZE':
          if len(parts) != 2:
            raise ValueError(f'Invalid .cube file {path}: LUT_3D_SIZE must have exactly 1 value')
          if size is not None:
            raise ValueError(f'Invalid .cube file {path}: duplicate LUT_3D_SIZE')
          size = int(parts[1])
          continue
        if key in ('DOMAIN_MIN', 'DOMAIN_MAX'):
          if len(parts) != 4:
            raise ValueError(f'Invalid .cube file {path}: {key} must have exactly 3 values')
          vals = tuple(float(v) for v in parts[1:])
          if not all(math.isfinite(v) for v in vals):
            raise ValueError(f'Invalid .cube file {path}: non-finite {key} value ({parts[1:]})')
          expected_domain = (0.0, 0.0, 0.0) if key == 'DOMAIN_MIN' else (1.0, 1.0, 1.0)
          if vals != expected_domain:
            raise ValueError(f'Invalid .cube file {path}: unsupported {key} {vals} (expected {expected_domain})')
          continue
        if len(parts) == 3:
          r_f, g_f, b_f = float(parts[0]), float(parts[1]), float(parts[2])
          if not (math.isfinite(r_f) and math.isfinite(g_f) and math.isfinite(b_f)):
            raise ValueError(f'Invalid .cube file {path}: non-finite RGB value ({parts[0]}, {parts[1]}, {parts[2]})')
          r = max(0, min(255, round(r_f * 255.0)))
          g = max(0, min(255, round(g_f * 255.0)))
          b = max(0, min(255, round(b_f * 255.0)))
          voxels.extend((b, g, r, 255))
        else:
          raise ValueError(f'Invalid .cube file {path}: unrecognized line {line!r}')
    if size is None or size < 1:
      raise ValueError(f'Invalid .cube file {path}: missing LUT_3D_SIZE')
    expected = size * size * size * 4
    if len(voxels) != expected:
      raise ValueError(f'Invalid .cube file {path}: RGB triple count does not match LUT_3D_SIZE^3 (got {len(voxels) // 4})')
    self._build_texture3d_xnb(size, size, size, bytes(voxels))
    return True

  def import_file(self, path, width=None, depth=None):
    path_lower = path.lower()
    if path_lower.endswith('.png'):
      self._import_lut_png(path, width=width, depth=depth)
      return
    elif path_lower.endswith('.cube'):
      self._import_cube(path)
      return
    super().import_file(path)
    if path_lower.endswith('.xnb'):
      self._parse_xnb_texture3d()

  def _extraction_path(self, target):
    initial_path = os.path.join(target, 'textures', '3d', os.path.basename(self.name))
    return get_unique_export_path(initial_path)


@entry('bink', b'\xBB')
class BinkEntry(EntryBase):
  """Represents a Bink asset.

  Bink is a video file format developed by RAD Game Tools, generally for
  full-motion video sequences. These entries don't contain all of that
  data, however, but instead merely contain references to those files.

  These entries are substantially more complicated in Hades' format, but 
  Hades doesn't seem to actually have these in its packages anymore. The
  correct parsing code is provided regardless.

  Because this entry doesn't really contain any data in and of itself,
  it cannot be exported to or imported from any format (other than the
  standard .entry)
  """
  def read_from(self, stream, isManifest=False, version=7):
    firstByte = stream.read(1)
    self.isAlpha = (firstByte == b'\x01')
    self.scaling = 1.0
    if firstByte == b'\xFF':
      num = stream.read_int()
      stream.read(1)
      if num > 0:
        self.scaling = stream.read_single()
    self.name = stream.read_string()

  def write_to(self, stream):
    pass

  def display_name(self):
    dispname = os.path.basename(self.name)
    return f'{self.entry_type()}: {dispname}'
  
  def extract(self, target, **kwargs):
    path = os.path.join(target, 'bink_refs')
    os.makedirs(path, exist_ok=True)
    super().extract(target, **kwargs)

  def _extraction_path(self, target):
    initial_path = os.path.join(target, 'bink_refs', os.path.basename(self.name))
    return get_unique_export_path(initial_path)


@entry('atlas', b'\xDE')
class AtlasEntry(EntryBase):
  """Represents an Atlas map.

  Often found in manifests, atlas entries are meant to be paired with 2D
  textures to map out the different sprites contained within a sprite sheet.
  The data in the entry essentially amounts to encoding of the positions and
  sizes of various rectangles representing different sprites.

  Atlas entries can be exported to and imported from .json files.
  """
  def read_from(self, stream, isManifest=False, version=7):
    stream.read(4)  # This is the size, but we don't care about this and it gets ignored
    self.version = 0
    numSubAtlases = int.from_bytes(stream.read(4), byteorder='big')
    if (numSubAtlases == 0x7FB1776B):   # Alt+B in IDA and xref this, should land in sgg::GameAssetManager::ReadManifestAtlas and sgg::GameAssetManager::ReadAtlas
      self.version = stream.read_int()
      numSubAtlases = stream.read_int()
    self.subAtlases = []
    for _ in range(0, numSubAtlases):
      name = stream.read_string()
      rect = {
        'x': stream.read_int(),
        'y': stream.read_int(),
        'width': stream.read_int(),
        'height': stream.read_int()
      }
      topLeft = {
        'x': stream.read_int(),
        'y': stream.read_int()
      }
      originalSize = {
        'x': stream.read_int(),
        'y': stream.read_int()
      }
      scaleRatio = {
        'x': stream.read_single(),
        'y': stream.read_single()
      }
      isMulti = False
      isMip = False
      isAlpha8 = False
      if (self.version > 0):
        flags = ord(stream.read(1))
        if (self.version > 1):
          isMulti = (flags & 1) != 0
          isMip = (flags & 2) != 0
          if (self.version > 3):
              isAlpha8 = (flags & 4) != 0
      hullPoints = []
      if (self.version > 2):
        hullCount = stream.read_int()
        for _ in range(0, hullCount):
          hullPoints.append({
            'x': stream.read_int(),
            'y': stream.read_int()
          })
      self.subAtlases.append({
        'name': name,
        'rect': rect,
        'topLeft': topLeft,
        'originalSize': originalSize,
        'scaleRatio': scaleRatio,
        'isMulti': isMulti,
        'isMip': isMip,
        'isAlpha8': isAlpha8,
        'hull': hullPoints
      })
    
    if (int.from_bytes(stream.read(1), byteorder='big') == 221) or isManifest:
      self.isReference = True
      self.referencedTextureName = stream.read_string()
      self.name = self.referencedTextureName
    else:
      self.isReference = False
      self.includedTexture = TextureEntry(stream, False, version)
      self.name = self.includedTexture.name
      self.referencedTextureName = ''

  def write_to(self, stream):
    contentsBytes = _BytesIO()
    contentsBytes.write_int(2142336875)
    contentsBytes.write_int(self.version)
    contentsBytes.write_int(len(self.subAtlases))
    for subAtlas in self.subAtlases:
      contentsBytes.write_string(subAtlas['name'])
      contentsBytes.write_int(subAtlas['rect']['x'])
      contentsBytes.write_int(subAtlas['rect']['y'])
      contentsBytes.write_int(subAtlas['rect']['width'])
      contentsBytes.write_int(subAtlas['rect']['height'])
      contentsBytes.write_int(subAtlas['topLeft']['x'])
      contentsBytes.write_int(subAtlas['topLeft']['y'])
      contentsBytes.write_int(subAtlas['originalSize']['x'])
      contentsBytes.write_int(subAtlas['originalSize']['y'])
      contentsBytes.write_single(subAtlas['scaleRatio']['x'])
      contentsBytes.write_single(subAtlas['scaleRatio']['y'])

      if (self.version > 0):
        flags = 1 if subAtlas['isMulti'] else 0
        flags = flags + (2 if subAtlas['isMip'] else 0)
        flags = flags + (4 if subAtlas['isAlpha8'] else 0)
        contentsBytes.write(bytes([flags]))

      if (self.version > 2):
        contentsBytes.write_int(len(subAtlas['hull']))
        for point in subAtlas['hull']:
          contentsBytes.write_int(point['x'])
          contentsBytes.write_int(point['y'])
      
    contentsBytes.write(bytes([221 if self.isReference else 0]))

    if self.isReference:
      contentsBytes.write_string(self.referencedTextureName)
    else:
      self.includedTexture.write_to(contentsBytes)

    buf = contentsBytes.getbuffer()
    stream.write_int(len(buf) - 35)     # Apparently the size is wrong. No one cares.
    stream.write(bytes(buf))

  def _export(self, path):
    # If the user didn't ask for a supported format, then don't export
    if os.path.splitext(path)[1] not in ['.json']:
      return super()._export(path)

    data = {
      'name': self.name,
      'version': self.version, 
      'subAtlases': self.subAtlases,
      'isReference': self.isReference,
      'referencedTextureName': self.referencedTextureName
    }

    with open(path, "w") as json_file:
      json_file.write(json.dumps(data))

    return True

  def extract(self, target, **kwargs):
    path = os.path.join(target, 'manifest')
    os.makedirs(path, exist_ok=True)
    self._export(self._extraction_path(target) + '.atlas.json')
    if not self.isReference:
      self.includedTexture.extract(target, **kwargs)

  def _import(self, path):
    # If the user didn't ask for a supported format, then don't export in this way
    if os.path.splitext(path)[1] not in ['.json']:
      return super()._import(path)

    with open(path, "r") as json_file:
      data = json.load(json_file)
      self.name = data['name']
      self.version = data['version']
      self.isReference = data['isReference']
      self.referencedTextureName = data['referencedTextureName']
      self.subAtlases = data['subAtlases']
    return True
  
  def _extraction_path(self, target):
    initial_path = os.path.join(target, 'manifest', os.path.basename(self.name))
    return get_unique_export_path(initial_path)


@entry('binkAtlas', b'\xEE')
class BinkAtlasEntry(EntryBase):
  """Represents a Bink atlas.

  Found in manifests of packages with Bink entries, Bink atlases serve
  a somewhat similar purpose as Atlas entries do for Textures. That
  said, bink files don't contain a bunch of imagery packed together
  like a spritesheet would, so the data in a Bink atlas is much simpler --
  it defines a bounding rectangle for the content, and allows for storage
  of a scaling factor to be used, presumably, by the game engine to enlarge
  or shrink the display of the asset.

  Currently does not support import or export (other than .entry)
  """
  def read_from(self, stream, isManifest=False, version=7):
    self.size = stream.read_int()
    self.version = stream.read_int()
    if (self.version < 1):
      raise Exception('Invalid Bink Atlas version')
    self.name = stream.read_string()
    self.width = stream.read_int()
    self.height = stream.read_int()
    if (self.version > 1):
      self.originalSize = {
        'x': stream.read_int(),
        'y': stream.read_int()
      }
      if (self.version > 2):
        self.scaling = stream.read_single()

  def write_to(self, stream):
    stream.write_int(self.size)
    stream.write_int(self.version)
    stream.write_string(self.name)
    stream.write_int(self.width)
    stream.write_int(self.height)
    if (self.version > 1):
      stream.write_int(self.originalSize['x'])
      stream.write_int(self.originalSize['y'])
      if (self.version > 2):
        stream.write_single(self.scaling)

  def extract(self, target, **kwargs):
    path = os.path.join(target, 'manifest')
    os.makedirs(path, exist_ok=True)
    super().extract(target, **kwargs)

  def _extraction_path(self, target):
    initial_path = os.path.join(target, 'manifest', os.path.basename(self.name))
    return get_unique_export_path(initial_path)


@entry('include', b'\xCC')
class IncludePackageEntry(EntryBase):
  """Represents a package include reference.

  These entries are simply references to other packages. When
  read by the game engine, the named packages are also loaded.

  Currently does not support import or export (other than .entry).
  """
  def read_from(self, stream, isManifest=False, version=7):
    self.name = stream.read_string()
  
  def write_to(self, stream):
    stream.write_string(self.name)

  def extract(self, target, **kwargs):
    if 'includes' in kwargs:
      kwargs['includes'].append(self.name)


@entry('spine', b'\xF0')
class SpineEntry(EntryBase):
  """Represents a spine asset.

  Spine is a 2D skeletal animation framework for video games.
  The data in a spine entry consist of an identifier, the spine
  data itself, and a texture atlas (using the libgdx format, not
  the format used by other atlases).

  Currently does not support import or export (other than .entry).
  """
  def read_from(self, stream, isManifest=False, version=7):
    self.version = ord(stream.read(1))
    self.name = stream.read_string()
    self.spineAtlas = stream.read_big_string()
    self.spineData = stream.read_big_string()

  def write_to(self, stream):
    stream.write(bytes([self.version]))
    stream.write_string(self.name)
    stream.write_big_string(self.spineAtlas)
    stream.write_big_string(self.spineData)

  def extract(self, target, **kwargs):
    path = os.path.join(target, 'spines')
    os.makedirs(path, exist_ok=True)
    super().extract(target, **kwargs)

  def _extraction_path(self, target):
    initial_path = os.path.join(target, 'spines', os.path.basename(self.name))
    return get_unique_export_path(initial_path)
