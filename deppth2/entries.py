from abc import ABC, abstractmethod
import os
import json
import struct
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
  if filename.endswith(".atlas.json"):
    entry = AtlasEntry()
    entry.import_file(filename)
    return entry
  elif filename.endswith(".png"):
    entry = TextureEntry()
    entry.import_file(filename)
    return entry
  return None

# DDS header constants
_DDS_MAGIC = b'DDS '
_DDS_HEADER_SIZE = 124
_DDS_DX10_HEADER_SIZE = 20
_DDSD_CAPS = 0x1
_DDSD_HEIGHT = 0x2
_DDSD_WIDTH = 0x4
_DDSD_PITCH = 0x8
_DDSD_PIXELFORMAT = 0x1000
_DDSD_MIPMAPCOUNT = 0x20000
_DDSD_LINEARSIZE = 0x80000
_DDSCAPS_COMPLEX = 0x8
_DDSCAPS_TEXTURE = 0x1000
_DDSCAPS_MIPMAP = 0x400000
_DDPF_ALPHAPIXELS = 0x1
_DDPF_ALPHA = 0x2
_DDPF_FOURCC = 0x4
_DDPF_RGB = 0x40
_DDPF_LUMINANCE = 0x20000

_DXGI_TO_XNB_FORMAT = {
    49: 27,  # DXGI_FORMAT_R8G8_UNORM -> LA
    65: 12,  # DXGI_FORMAT_A8_UNORM -> A8
    77: 6,   # DXGI_FORMAT_BC3_UNORM -> BC3/DXT5
    78: 6,   # DXGI_FORMAT_BC3_UNORM_SRGB -> BC3/DXT5
    87: 0,   # DXGI_FORMAT_B8G8R8A8_UNORM -> BGRA
    91: 0,   # DXGI_FORMAT_B8G8R8A8_UNORM_SRGB -> BGRA
    98: 28,  # DXGI_FORMAT_BC7_UNORM -> BC7
    99: 28,  # DXGI_FORMAT_BC7_UNORM_SRGB -> BC7
}


_UNCOMPRESSED_BPP = {
    0: 4,   # BGRA
    27: 2,  # LA
    12: 1,  # A8
}


def _expected_dds_payload_size(xnb_format, width, height, mip_count):
    total = 0
    w, h = width, height
    if xnb_format in (6, 28):
        for _ in range(mip_count):
            total += max(1, (w + 3) // 4) * max(1, (h + 3) // 4) * 16
            w = max(1, w >> 1)
            h = max(1, h >> 1)
    elif xnb_format in _UNCOMPRESSED_BPP:
        bpp = _UNCOMPRESSED_BPP[xnb_format]
        for _ in range(mip_count):
            total += w * h * bpp
            w = max(1, w >> 1)
            h = max(1, h >> 1)
    else:
        raise ValueError(f'Unsupported XNB surface format: {xnb_format}')
    return total


def _safe_rel_path(name):
    """Normalize a package entry path into a safe relative path without traversal."""
    parts = []
    for part in name.replace('\\', '/').split('/'):
        if not part or part in ('.', '..'):
            continue
        if ':' in part:
            continue
        parts.append(part)
    if not parts:
        raise ValueError(f'Invalid entry path: {name!r}')
    return os.path.join(*parts)


def parse_dds_header(data):
    """Parse a DDS file header (128-byte legacy or 148-byte DX10).

    Returns (xnb_format, width, height, mip_count, header_size).
    """
    if len(data) < 4 + _DDS_HEADER_SIZE or data[:4] != _DDS_MAGIC:
        raise ValueError('Invalid DDS header: missing DDS magic or truncated header')

    dw_size, dw_flags, height, width, _pitch, _depth, mip_count = struct.unpack_from('<7I', data, 4)
    if dw_size != _DDS_HEADER_SIZE:
        raise ValueError(f'Invalid DDS header size: expected {_DDS_HEADER_SIZE}, got {dw_size}')

    if width < 1 or height < 1 or width >= 0x80000000 or height >= 0x80000000:
        raise ValueError(f'Invalid DDS dimensions: {width}x{height}')

    if dw_flags & _DDSD_MIPMAPCOUNT:
        if mip_count < 1 or mip_count > max(width, height).bit_length():
            raise ValueError(f'Invalid DDS mip count: {mip_count} for {width}x{height}')
    else:
        mip_count = 1

    pf_size, pf_flags, fourcc, rgb_bits, r_mask, g_mask, b_mask, a_mask = struct.unpack_from('<II4s5I', data, 76)
    if pf_size != 32:
        raise ValueError(f'Invalid DDS pixel format size: expected 32, got {pf_size}')

    header_size = 4 + _DDS_HEADER_SIZE
    xnb_format = None

    if pf_flags & _DDPF_FOURCC:
        if fourcc == b'DX10':
            if len(data) < header_size + _DDS_DX10_HEADER_SIZE:
                raise ValueError('Invalid DX10 DDS header: truncated DX10 extension')
            dxgi_format, resource_dimension, misc_flag, array_size, _misc_flags2 = struct.unpack_from('<5I', data, header_size)
            if resource_dimension != 3:
                raise ValueError(f'Unsupported DX10 resource dimension: {resource_dimension}')
            if array_size != 1:
                raise ValueError(f'Unsupported DX10 array size: {array_size}')
            if misc_flag & 0x4:
                raise ValueError('Unsupported DX10 cubemap texture')
            header_size += _DDS_DX10_HEADER_SIZE
            xnb_format = _DXGI_TO_XNB_FORMAT.get(dxgi_format)
            if xnb_format is None:
                raise ValueError(f'Unsupported DXGI format in DDS: {dxgi_format}')
        elif fourcc == b'DXT5':
            xnb_format = 6
        else:
            raise ValueError(f'Unsupported DDS FourCC: {fourcc!r}')
    elif (pf_flags & _DDPF_RGB) and rgb_bits == 32:
        if r_mask == 0x00FF0000 and g_mask == 0x0000FF00 and b_mask == 0x000000FF and a_mask == 0xFF000000:
            xnb_format = 0
        else:
            raise ValueError(f'Unsupported 32-bit DDS RGB masks: R={r_mask:#x} G={g_mask:#x} B={b_mask:#x} A={a_mask:#x}')
    elif (pf_flags & _DDPF_ALPHA) and rgb_bits == 8:
        if a_mask != 0xFF:
            raise ValueError(f'Unsupported 8-bit DDS alpha mask: A={a_mask:#x}')
        xnb_format = 12
    elif (pf_flags & _DDPF_LUMINANCE) and (pf_flags & _DDPF_ALPHAPIXELS) and rgb_bits == 16:
        if r_mask != 0x00FF or a_mask != 0xFF00:
            raise ValueError(f'Unsupported 16-bit DDS LA masks: R={r_mask:#x} A={a_mask:#x}')
        xnb_format = 27
    else:
        raise ValueError(f'Unsupported DDS pixel format: flags={pf_flags:#x}, bits={rgb_bits}')

    return xnb_format, width, height, mip_count, header_size


def build_dds_header(imgformat, width, height, mip_count=1):
    """Build a valid DDS header (148-byte DX10 for BC7, 128-byte legacy for others)."""
    if not (1 <= width < 0x80000000) or not (1 <= height < 0x80000000):
        raise ValueError(f'Invalid DDS dimensions: {width}x{height}')
    if not (1 <= mip_count <= max(width, height).bit_length()):
        raise ValueError(f'Invalid DDS mip count: {mip_count} for {width}x{height}')
    dw_flags = _DDSD_CAPS | _DDSD_HEIGHT | _DDSD_WIDTH | _DDSD_PIXELFORMAT
    dw_caps = _DDSCAPS_TEXTURE
    if mip_count > 1:
        dw_flags |= _DDSD_MIPMAPCOUNT
        dw_caps |= _DDSCAPS_COMPLEX | _DDSCAPS_MIPMAP

    dx10_ext = b''
    if imgformat == 28:  # BC7_UNORM
        dw_flags |= _DDSD_LINEARSIZE
        pitch_or_linear = max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * 16
        pf = struct.pack('<II4s5I', 32, _DDPF_FOURCC, b'DX10', 0, 0, 0, 0, 0)
        dx10_ext = struct.pack('<5I', 98, 3, 0, 1, 0)  # DXGI_FORMAT_BC7_UNORM, TEXTURE2D
    elif imgformat == 6:  # BC3/DXT5
        dw_flags |= _DDSD_LINEARSIZE
        pitch_or_linear = max(1, (width + 3) // 4) * max(1, (height + 3) // 4) * 16
        pf = struct.pack('<II4s5I', 32, _DDPF_FOURCC, b'DXT5', 0, 0, 0, 0, 0)
    elif imgformat == 0:  # BGRA
        dw_flags |= _DDSD_PITCH
        pitch_or_linear = width * 4
        pf = struct.pack('<II4s5I', 32, _DDPF_RGB | _DDPF_ALPHAPIXELS, b'\x00\x00\x00\x00', 32,
                         0x00FF0000, 0x0000FF00, 0x000000FF, 0xFF000000)
    elif imgformat == 12:  # A8
        dw_flags |= _DDSD_PITCH
        pitch_or_linear = width
        pf = struct.pack('<II4s5I', 32, _DDPF_ALPHA, b'\x00\x00\x00\x00', 8,
                         0, 0, 0, 0xFF)
    elif imgformat == 27:  # LA
        dw_flags |= _DDSD_PITCH
        pitch_or_linear = width * 2
        pf = struct.pack('<II4s5I', 32, _DDPF_LUMINANCE | _DDPF_ALPHAPIXELS, b'\x00\x00\x00\x00', 16,
                         0x00FF, 0, 0, 0xFF00)
    else:
        raise ValueError(f'Unsupported XNB surface format for DDS export: {imgformat}')

    if pitch_or_linear > 0xFFFFFFFF:
        raise ValueError(f'DDS pitch or linear size exceeds uint32 range: {pitch_or_linear}')

    header = struct.pack('<7I', _DDS_HEADER_SIZE, dw_flags, height, width, pitch_or_linear, 0, mip_count)
    reserved1 = b'\x00' * 44
    caps = struct.pack('<5I', dw_caps, 0, 0, 0, 0)
    return _DDS_MAGIC + header + reserved1 + pf + caps + dx10_ext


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
    if len(data) < 10 or data[:4] != b'XNBw':
        raise ValueError('Invalid XNB header: missing XNBw magic or truncated header')
    dataio = _BytesIO(data)
    dataio.seek(4)
    xnbversion = ord(dataio.read(1))
    if xnbversion not in (5, 6):
        raise ValueError(f'Invalid XNB Version: {xnbversion}')
    flags = dataio.read(1)
    if flags != b'\x00':
        raise NotImplementedError(f'Cannot export compressed XNB data. Flags: {flags}')
    dataio.read(4)  # file length
    if xnbversion == 5:
        try:
            if dataio.tell() >= len(data):
                raise ValueError('Truncated XNB v5 header')
            num = dataio.read_7bit_encoded_int()
            if num > len(data) - dataio.tell():
                raise ValueError(f'Invalid XNB v5 type reader count: {num}')
            for _ in range(num):
                if dataio.tell() >= len(data):
                    raise ValueError('Truncated XNB v5 type reader entry')
                name_len = dataio.read_7bit_encoded_int()
                if not (0 <= name_len <= len(data) - dataio.tell()):
                    raise ValueError(f'Invalid XNB v5 type reader name length: {name_len}')
                dataio.read(name_len)
                if len(data) - dataio.tell() < 4:
                    raise ValueError('Truncated XNB v5 type reader version')
                dataio.read_int('little')
            if dataio.tell() >= len(data):
                raise ValueError('Truncated XNB v5 shared resource count')
            dataio.read_7bit_encoded_int()
            if dataio.tell() >= len(data):
                raise ValueError('Truncated XNB v5 asset type index')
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
    if os.path.splitext(path)[1] != '.entry':
      return False

    with _FileIO(path, 'wb') as f:
      f.write(self._typeCode)     # Write the type code byte
      self.write_to(f)            # Then write byte data for the entry
    return True

  def _import(self, path):
    # If the extension isn't .entry, then we're out of ideas on how to import
    if os.path.splitext(path)[1] != '.entry':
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
    if os.path.splitext(path)[1] != '.xnb':
      return super()._export(path)
    
    os.makedirs(os.path.dirname(path), exist_ok=True)

    with open(path, 'wb') as f:
      f.write(self.data)

    return True

  def _import(self, path):
    if os.path.splitext(path)[1] != '.xnb':
      return super()._import(path)

    with open(path, 'rb') as f:
      self.data = f.read()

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
    if kwargs.get('subtextures', False):
      include_mip = kwargs.get("include_mip", False)
      self._export_subtextures(os.path.join(target, 'textures'), include_mip)
    else:
      export_dds = kwargs.get('export_dds', False)
      ext = '.dds' if export_dds else '.png'
      out_base = self._extraction_path(target)
      os.makedirs(os.path.dirname(out_base), exist_ok=True)
      self._export(out_base + ext)

  def _export(self, path):
    ext = os.path.splitext(path)[1].lower()
    if ext == '.dds':
      return self._export_dds(path)
    # If the user didn't ask for a supported image format, then don't export
    if ext not in ['.png', '.jpg', '.bmp']:
      return super()._export(path)

    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    self._get_image().save(path)
    return True

  def _parse_xnb_texture2d(self):
    _, dataio = _parse_xnb_v6_or_v5_header(self.data)
    if len(self.data) - dataio.tell() < 20:
      raise ValueError('Truncated XNB Texture2D header')
    imgformat = dataio.read_int('little')
    width = dataio.read_int('little')
    height = dataio.read_int('little')
    mip_count = dataio.read_int('little')
    numbytes = dataio.read_int('little')
    if numbytes < 0:
      raise ValueError(f'Invalid XNB Texture2D payload size: {numbytes}')
    imgbytes = dataio.read(numbytes)
    if len(imgbytes) != numbytes:
      raise ValueError(f'Truncated XNB Texture2D payload: expected {numbytes} bytes, got {len(imgbytes)}')
    return imgformat, width, height, mip_count, imgbytes

  def _export_dds(self, path):
    imgformat, width, height, mip_count, imgbytes = self._parse_xnb_texture2d()
    self.imgsize = (width, height)
    self.mip_count = mip_count
    header = build_dds_header(imgformat, width, height, mip_count)
    os.makedirs(os.path.dirname(path) or '.', exist_ok=True)
    with open(path, 'wb') as f:
      f.write(header)
      f.write(imgbytes)
    return True

  @requires('PIL.Image')
  def _get_image(self):
    imgformat, width, height, mip_count, imgbytes = self._parse_xnb_texture2d()
    self.imgsize = (width, height)
    self.mip_count = mip_count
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
  
  def _import_image_data(self, path):
    if os.path.splitext(path)[1].lower() == '.dds':
      xnb_inner_data = self._create_inner_xnb_dds(path)
    else:
      xnb_inner_data = self._create_inner_xnb_from_file(path)

    self.data = _build_xnb_v6(xnb_inner_data)
    self.size = len(self.data)

  @requires('PIL.Image')
  def _create_inner_xnb_from_file(self, path):
    image = PIL.Image.open(path)
    return self._create_inner_xnb(image)
  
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

  def _create_inner_xnb_dds(self, path):
    with open(path, 'rb') as f:
      raw = f.read()
    xnb_format, width, height, mip_count, header_size = parse_dds_header(raw)
    imgbytes = raw[header_size:]
    expected_size = _expected_dds_payload_size(xnb_format, width, height, mip_count)
    if len(imgbytes) == 0 or len(imgbytes) < expected_size:
      raise ValueError(
          f'Truncated DDS payload: expected at least {expected_size} bytes, got {len(imgbytes)}'
      )
    self.mip_count = mip_count
    dataio = _BytesIO()
    dataio.write_int(xnb_format, 'little')
    dataio.write_int(width, 'little')
    dataio.write_int(height, 'little')
    dataio.write_int(mip_count, 'little')
    dataio.write_int(len(imgbytes), 'little')
    dataio.write(imgbytes)
    return dataio.getvalue()

  def import_file(self, path):
    # If the user didn't give a supported image format, don't import here
    if os.path.splitext(path)[1].lower() not in ['.png', '.jpg', '.bmp', '.dds']:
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
    if self.manifest_entry is None and ('\\' in self.name or '/' in self.name):
      rel_path = _safe_rel_path(self.name)
      rel_lower = rel_path.lower()
      atlas_prefix = os.path.join('temp', 'win', 'atlases').lower()
      if not (rel_lower == atlas_prefix or rel_lower.startswith(atlas_prefix + os.sep)):
        initial_path = os.path.join(target, 'textures', '3d', rel_path)
        return get_unique_export_path(initial_path)
    initial_path = os.path.join(target, 'textures', 'atlases', os.path.basename(_safe_rel_path(self.name)))
    return get_unique_export_path(initial_path)


@entry('texture3d', b'\xAA')
class Texture3DEntry(XNBAssetEntryBase):
  """Represents a 3D Texture asset.

  These entires represent encoded three-dimensional images. The data within
  is essentially a stack of 2-d images -- you could imagine the data as voxels.
  3-d modeling/rendering software generally assumes an image format consisting
  of defined surfaces and shapes instead. It is therefore difficult to export
  this type of asset to something useful, unlike it's 2D cousin.

  For now, exporting and importing to anything other than .xnb or .entry is
  unsupported.
  """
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
