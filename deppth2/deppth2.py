"""Top-level API exposure of package actions"""

__version__ = "0.1.7.0"

import os
import sys
import fnmatch
import subprocess
import tempfile
import shutil

from importlib import resources
from pathlib import Path
from .sggpio import PackageWithManifestReader, PackageWithManifestWriter, PackageReader, PackageWriter
from .entries import AtlasEntry, TextureEntry, Texture3DEntry

DEFAULT_GRANNY_MIP_COUNT = 6

def list_contents(name, *patterns, logger=lambda s: None):
  with PackageWithManifestReader(name) as f:
    for entry in f:
      if not _entry_match(patterns, entry):
        continue

      logger(f'{entry.name}')

      atlas = entry.manifest_entry
      if atlas and hasattr(atlas, 'subAtlases'):
        for subatlas in atlas.subAtlases:
          subname = subatlas['name']
          logger(f'  {subname}')

def extract(package, target_dir, *entries, subtextures=False, logger=lambda s: None, include_mip=False, lut_format='png'):
  includes = []

  if len(target_dir) == 0:
    target_dir = os.path.splitext(package)[0]

  if subtextures and not include_mip:
    logger('Ignoring extraction of lower mip level sub textures.')

  os.makedirs(target_dir, exist_ok=True)
  with PackageWithManifestReader(package) as f:
    if f.manifest is None and subtextures:
      logger('Exporting subtextures requires a manifest. --subtextures flag ignored')
      subtextures=False

    for entry in f:
      if not _entry_match(entries, entry):
        continue

      logger(f'Extracting entry {entry.name}')
      allow_subtextures = subtextures
      if subtextures and entry.manifest_entry is None:
        allow_subtextures = False
        logger(f'No atlas for subtextures found. Subtextures for this entry will not be extracted.')
      entry.extract(target_dir, subtextures=allow_subtextures, include_mip=include_mip, lut_format=lut_format)

    if not f.manifest is None:
      for entry in f.manifest.values():
        if not _entry_match(entries, entry):
          continue

        logger(f'Extracting manifest entry {entry.name}')
        entry.extract(target_dir, subtextures=subtextures, includes=includes, include_mip=include_mip, lut_format=lut_format)

    if len(includes) > 0:
      include_dir = os.path.join(target_dir, 'manifest')
      os.makedirs(include_dir, exist_ok=True)
      with open(os.path.join(include_dir, 'includes.txt'), 'w') as inc_f:
        logger(f'Writing includes to {inc_f.name}')
        for include in includes:
          inc_f.write(include)
          inc_f.write('\n')

def pack(source_dir, package, *entries, subtextures=False, logger=lambda s: None, codec='RGBA'):
  curdir = os.getcwd()
  source = os.path.join(curdir, source_dir)
  target = package

  if len(target) == 0:
    target = f'{os.path.basename(source)}.pkg'

  logger(f'Packing {source} to target package {target}')

  source_lut_dir = os.path.join(source, 'textures', '3d')

  if subtextures:
    temp_dir = source + '_temp'
    logger('Creating Texture Atlases...')
    pack_subtextures(os.path.join(source, 'textures'), temp_dir, f'{os.path.splitext(target)[0]}_Textures', width=4096, height=4096)
    logger('Success!')
    source = temp_dir

  texconv = False
  if codec.lower() == 'bc7':
    texconv = True
    texconvformat = 'BC7_UNORM'

  atlases_dir = os.path.join(source, 'textures', 'atlases')
  if texconv and os.path.isdir(atlases_dir) and any(
    f.lower().endswith('.png') for f in os.listdir(atlases_dir)
  ):
    # All png atlases, chosen format, overwrite, no mipmap levels
    do_texconv(atlases_dir, texconvformat)

  lut_entries = _collect_lut_entries(source_lut_dir, entries)

  manifest_dir = os.path.join(source, 'manifest')
  manifest_entries = []
  if os.path.isdir(manifest_dir):
    logger('Scanning Manifest')
    for filename in os.listdir(manifest_dir):
      if filename.endswith('.json'):
        entry = _load_manifest_entry(os.path.join(manifest_dir, filename))
        if not _entry_match(entries, entry):
          continue
        logger(entry.name)
        manifest_entries.append(entry)
  elif not os.path.isdir(source_lut_dir):
    raise FileNotFoundError(f'Manifest directory not found: {manifest_dir}')
  elif not lut_entries:
    raise ValueError(f'No matching 3D LUTs found in {source_lut_dir!r} and manifest directory not found: {manifest_dir}')

  prepared_luts = []
  for lut_entry, lut_path in lut_entries:
    logger(f'Importing 3D LUT {lut_path}')
    lut_entry.import_file(lut_path)
    prepared_luts.append((lut_entry, lut_path))

  with PackageWriter(target, compressor='lz4') as pkg_writer, PackageWriter(f'{target}_manifest') as manifest_writer:
    for manifest_entry in manifest_entries:
      entry_name = os.path.basename(manifest_entry.name)
      entry_sheet_path = os.path.join(source, 'textures', 'atlases', f'{entry_name}.DDS')
      if not os.path.exists(entry_sheet_path):
        entry_sheet_path = os.path.join(source, 'textures', 'atlases', f'{entry_name}.png')
      if os.path.exists(entry_sheet_path):
        logger(f'Packing {entry_sheet_path}')
        manifest_writer.write_entry(manifest_entry)
        texture_entry = TextureEntry()
        texture_entry.name = manifest_entry.referencedTextureName
        texture_entry.import_file(entry_sheet_path)
        pkg_writer.write_entry(texture_entry)
      else:
        logger(f'Could not find atlas image for {entry_sheet_path}. Entry will be skipped.')

    for lut_entry, lut_path in prepared_luts:
      logger(f'Packing 3D LUT {lut_path}')
      pkg_writer.write_entry(lut_entry)

def pack_3d(source_dir, package, logger=lambda s: None, codec='BC7', is3D=False, mip_count=DEFAULT_GRANNY_MIP_COUNT):
  curdir = os.getcwd()
  source = os.path.join(curdir, source_dir)
  target = package or f'{Path(source).name}.pkg'
  if not target.lower().endswith('.pkg'):
    target += '.pkg'
  basename = os.path.splitext(os.path.basename(target))[0]

  if mip_count < 1:
    raise ValueError('--mip-count must be positive')

  logger(f'Packing {source} to target package {target}')
  temp_dir = tempfile.mkdtemp()
  try:
    temp_dir_path = Path(temp_dir)
    
    do_texconv(source, "BC7_UNORM", temp_dir, True, mip_count)

    with PackageWriter(target, compressor='lz4') as pkg_writer:
      texture_paths = Path(source).rglob("*.png",  case_sensitive=False)
      for texture_path in texture_paths:
        dds_path = (temp_dir_path / texture_path.relative_to(source)).with_suffix(".DDS")
        texture_entry = TextureEntry(mip_count=mip_count)
        texture_entry.name = os.path.join(basename, texture_path.relative_to(source).with_suffix(""))
        texture_entry.import_file(dds_path)
        pkg_writer.write_entry(texture_entry)
        logger(texture_entry.name)
  finally:
    shutil.rmtree(temp_dir)

def patch(name, *patches, logger=lambda s : None):
  # Rename existing package/manifest so we can edit in place
  package_old_path = f'{name}.old'
  os.replace(name, package_old_path)
  manifest_path = f'{name}_manifest'
  manifest_old_path = f'{package_old_path}_manifest'
  os.replace(manifest_path, manifest_old_path)

  # Get the entries to replace in the package from the patches
  patch_entries = {}
  for patch in patches:
    for entry in PackageWithManifestReader(patch):
      patch_entries[entry.name] = entry

  # Open the old package for reading and a new package for writing
  with PackageWithManifestReader(package_old_path) as source, PackageWithManifestWriter(name, compressor=source.compressor, version=source.version) as target:
    # Scan source package, replacing entries with the patched versions if present
    for entry in source:
      if entry.name in patch_entries:
        # Write the entry from the patches
        logger(f'Applying patch to entry {entry.name}')
        target.write_entry_with_manifest(patch_entries.pop(entry.name))
      else:
        # No matching entry in patches, so just write the original entry
        logger(f'No patch for entry {entry.name}, using original entry')
        target.write_entry_with_manifest(entry)

    # Append any entries in patches that weren't in the source
    for entry in patch_entries.values():
      logger(f'Appending entry {entry.name}')
      target.write_entry_with_manifest(entry)

  # Delete the old files
  os.remove(package_old_path)
  os.remove(manifest_old_path)

def _lut_entry_name(filename):
  lower = filename.lower()
  if lower.endswith('.lut.png'):
    stem = filename[:-8]
  elif lower.endswith('.cube'):
    stem = filename[:-5]
  elif lower.endswith('.xnb'):
    stem = filename[:-4]
  else:
    return None
  if not stem:
    raise ValueError(f'Invalid 3D LUT filename: {filename!r}')
  return stem

def _collect_lut_entries(lut_dir, patterns):
  lut_entries = []
  if os.path.islink(lut_dir) or getattr(os.path, 'isjunction', lambda _: False)(lut_dir):
    raise ValueError(f'Refusing to follow symlinked 3D LUT directory: {lut_dir!r}')
  if not os.path.isdir(lut_dir):
    return lut_entries

  seen_names = {}
  for filename in sorted(os.listdir(lut_dir)):
    full_path = os.path.join(lut_dir, filename)
    lut_name = _lut_entry_name(filename)
    if lut_name is None:
      continue
    if os.path.islink(full_path):
      raise ValueError(f'Refusing to follow symlink in 3D LUT directory: {full_path!r}')
    if not os.path.isfile(full_path):
      continue
    lut_key = lut_name.casefold()
    if lut_key in seen_names:
      raise ValueError(f'Duplicate 3D LUT entry name {lut_name!r}: {seen_names[lut_key]!r} and {filename!r}')
    seen_names[lut_key] = filename
    entry = Texture3DEntry()
    entry.name = lut_name
    if not _entry_match(patterns, entry):
      continue
    lut_entries.append((entry, full_path))
  return lut_entries

def _load_manifest_entry(filename):
  if filename.endswith(".atlas.json"):
    entry = AtlasEntry()
    entry.import_file(filename)
    return entry
  else:
    raise NotImplementedError('Unsupported manifest file type')

def _entry_match(patterns, entry):
  if patterns is None or len(patterns) == 0:
    return True
  else:
    for pattern in patterns:
      if fnmatch.fnmatch(entry.short_name(), pattern):
        return True
  return False

def pack_subtextures(source_dir, target_dir, basename, width=4096, height=4096, include_hulls=False):
  from .texpacking import build_atlases, transform_atlas

  tex_dir = os.path.join(target_dir, 'textures', 'atlases')
  atlas_dir = os.path.join(target_dir, 'manifest')

  os.makedirs(tex_dir, exist_ok=True)
  os.makedirs(atlas_dir, exist_ok=True)

  hulls, namemap = build_atlases(source_dir, tex_dir, basename, (width, height), include_hulls=include_hulls)

  # Switch working directory to where the textures and base atlases are
  wd = os.getcwd()
  os.chdir(tex_dir)

  index = 0
  target_dir = os.path.join('..','..','manifest')
  while os.path.exists(f'{basename}{index}.json'):
    transform_atlas(f'{basename}{index}.json', namemap, hulls, source_dir, target_dir)
    index += 1

  # Restore old working directory
  os.chdir(wd)

def get_texconv_path():
  # Returns the absolute path to texconv.exe inside the package
  return str(resources.files("deppth2").joinpath("texconv/texconv.exe"))

def do_texconv(source_dir, format, target_dir=None, is3D=False, mip_count=1):
  texconv_exe = get_texconv_path()
  target_dir = target_dir or source_dir
  recursive_flag = is3D and "-r:keep" or "-r"
  subprocess.run([texconv_exe, recursive_flag, os.path.join(source_dir, "*.png"),
                    "-f", format, "-y", "-m", str(mip_count), "-o", target_dir, "--ignore-srgb"], check=is3D)
