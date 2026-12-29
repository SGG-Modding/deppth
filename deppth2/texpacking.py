from pathlib import Path
from .utils import requires
from deppth2.entries import AtlasEntry

import json, os, shutil, re, tempfile, traceback

try:
    import PyTexturePacker
    import PIL.Image
except ImportError as e:
    print("These scripts requires the PyTexturePacker and pillow packages. Please install them with pip.")

LOW_RES_SCALE_RATIO = 1.5

# To use these scripts, you'll need to pip install scipy and PyTexturePacker in addition to deppth and pillow
@requires('PIL.Image', 'PyTexturePacker')
def build_atlases(source_dir, target_dir, basename, size, include_hulls=False):
    files = find_files(source_dir)
    hulls = {}
    namemap = {}
    for filename in files:
        # Build hulls for each image so we can store them later
        if include_hulls:
            hulls[filename.name] = get_hull_points(filename)
        else:
            hulls[filename.name] = []
            namemap[filename.name] = str(filename)

    # Perfom the packing. This will create the spritesheets and primitive atlases, which we'll need to turn to usable ones
    packer = PyTexturePacker.Packer.create(max_width=size[0], max_height=size[1], bg_color=0x00000000, atlas_format='json',
        enable_rotated=False, trim_mode=1, border_padding=0, shape_padding=0)
    packer.pack(files, f'{basename}%d', target_dir)

    return (hulls, namemap)

@requires('PIL.Image')
def shrink_image(image_path, ratio = LOW_RES_SCALE_RATIO):
    with PIL.Image.open(image_path) as img:
        original_size = img.size
        new_size = (round(original_size[0]/ratio), round(original_size[1]/ratio))
        resized = img.resize(new_size, PIL.Image.Resampling.LANCZOS)
    resized.save(image_path)
    actual_ratio = {
        "x": original_size[0]/new_size[0],
        "y": original_size[1]/new_size[1],
    }
    return actual_ratio, resized.size

@requires('PIL.Image', 'PyTexturePacker')
def build_atlases_hades(source_dir, target_dir, deppth2_pack=True, include_hulls=False, logger=lambda s: None, codec='RGBA', lowres=False):
    """
    Build texture atlases from images within a source directory.

    Args:
        source_dir (str): The root directory to recursively search for images.
        target_dir (str): The target directory where the atlases will be saved. The atlases filenames will be named after the target directory name. The .pkg file too. (If created)
        deppth2_pack (bool, optional): If True, automatically call pack for putting the built atlases into a SGG .pkg file. Defaults to True.
        include_hulls (bool, optional): If True, computes convex hull points of images and includes them in the atlas data. Defaults to False.
        logger (callable, optional): A logging function that accepts a single string argument. Defaults to a no-op (does nothing).
        codec (str, optional): the codec in which to encode the textures. Supported codecs: 'RGBA', 'BC7'.
        lowres (bool, optional): If True, creates low resolution texture package by resizing all textures before packing them.

    Returns:
        None
    """

    print("Targetted dir:", target_dir)
    basename = os.path.splitext(os.path.basename(target_dir))[0]
    print("_PLUGIN.guid, basename:", basename)

    # Regex check to make sure user inserts a mod guid type basename
    regexpattern = r"^[a-z0-9]+(\w+[a-z0-9])?-\w+$"
    if re.match(regexpattern, basename, flags=re.I|re.A):
        pass
    else:
        print("Please provide a target with your mod guid, example ThunderstoreTeamName-Modname")
        return

    lut_files = find_lut_files(source_dir)
    files = find_files(source_dir)
    if not files and not lut_files:
        raise ValueError(f"No packable textures or 3D LUTs found in {source_dir!r}")

    if lut_files:
        from .deppth2 import _lut_entry_name
        from .entries import Texture3DEntry
        seen_lut_names = {}
        for lut_path in lut_files:
            lut_name = _lut_entry_name(lut_path.name)
            lut_key = lut_name.casefold()
            if lut_key in seen_lut_names:
                raise ValueError(
                    f"Duplicate 3D LUT entry name {lut_name!r}: {seen_lut_names[lut_key]!r} and {str(lut_path)!r}"
                )
            seen_lut_names[lut_key] = str(lut_path)
            if deppth2_pack:
                probe = Texture3DEntry()
                probe.name = lut_name
                probe.import_file(str(lut_path))

    if os.path.isdir(target_dir) == True:
        print(f"Target directory {target_dir} already exists, deleting it.")
        shutil.rmtree(target_dir)
    os.mkdir(target_dir)
    os.mkdir(os.path.join(target_dir, "manifest"))
    os.mkdir(os.path.join(target_dir, "textures"))
    os.mkdir(os.path.join(target_dir, "textures", "atlases"))

    if lut_files:
        lut_target_dir = os.path.join(target_dir, "textures", "3d")
        os.makedirs(lut_target_dir, exist_ok=True)
        for lut_path in lut_files:
            shutil.copyfile(lut_path, os.path.join(lut_target_dir, lut_path.name))
    hulls = {}
    namemap = {}
    scaleRatioMap = {}
    manifestHulls = {}

    temp_name_mapping = {}
    temp_files = []
    manifest_paths = [] # Manifest Path Start

    if files:
        for file_path in files:
            rel_path = os.path.relpath(file_path, source_dir)
            namemap[rel_path] = str(file_path)
            scaleRatioMap[rel_path] = get_scale_ratio(file_path)

        # Create temporary images with unique names for PyTexturePacker to not override when creating the json file
        temp_dir = tempfile.mkdtemp()
        try:
            for rel_path, original_path in namemap.items():
                temp_filename = f"img_{len(temp_files)}.png"
                temp_path = os.path.join(temp_dir, temp_filename)

                shutil.copyfile(original_path, temp_path)
                shrink_ratio = None
                if lowres:
                    shrink_ratio, new_size = shrink_image(temp_path)
                    scaleRatioMap[rel_path]["x"] *= shrink_ratio["x"]
                    scaleRatioMap[rel_path]["y"] *= shrink_ratio["y"]

                if include_hulls:
                    hulls[rel_path] = get_hull_points(temp_path)
                if not hulls.get(rel_path):
                    manifest_hull = get_hull_from_manifest(original_path, shrink_ratio)
                    if lowres:
                        hulls[rel_path] = [(point["x"], point["y"]) for point in manifest_hull]
                    else:
                        manifestHulls[rel_path] = manifest_hull

                temp_files.append(temp_path)
                temp_name_mapping[temp_filename] = rel_path

            packer = PyTexturePacker.Packer.create(max_width=4096, max_height=4096, bg_color=0x00000000, atlas_format='json',
                enable_rotated=False, trim_mode=1, border_padding=0, shape_padding=1)
            try:
                packer.pack(temp_files, f'{basename}%d')#use temp instead
            except OSError as error:
                # PyTexturePacker leaves its input handle in the traceback if decoding fails
                while error is not None:
                    traceback.clear_frames(error.__traceback__)
                    error = error.__cause__ or error.__context__
                raise
        finally:
            shutil.rmtree(temp_dir)

        # Now, loop through the atlases made and transform them to be the right format
        index = 0
        atlases = []
        while os.path.exists(f'{basename}{index}.json'):
            with open(f'{basename}{index}.json', 'r') as f:
                original_data = json.load(f)

            # Set the temporary frame names back to path version
            new_frames = {}
            for temp_filename, frame_data in original_data['frames'].items():
                final_path = temp_name_mapping[temp_filename].replace('/', '\\')
                new_frames[final_path] = frame_data

            original_data['frames'] = new_frames

            with open(f'{basename}{index}.json', 'w') as f:
                json.dump(original_data, f, indent=2)

            atlases.append(transform_atlas(target_dir, basename, f'{basename}{index}.json', namemap, hulls, source_dir, manifest_paths, scaleRatioMap=scaleRatioMap, manifestHulls=manifestHulls))
            os.remove(f'{basename}{index}.json')
            index += 1

        # Now, loop through the atlas images made and move them to the package folder
        index = 0
        while os.path.exists(f'{basename}{index}.png') or os.path.exists(f'{basename}{index}.dds'):
            try:
                os.rename(f'{basename}{index}.png', os.path.join(target_dir, "textures", "atlases", f'{basename}{index}.png'))
            except:
                pass
            try:
                os.rename(f'{basename}{index}.dds', os.path.join(target_dir, "textures", "atlases", f'{basename}{index}.dds'))
            except:
                pass
            index += 1

    # Create the packages
    if deppth2_pack:
        from .deppth2 import pack
        pack(target_dir, f'{target_dir}.pkg', *[], logger=lambda s: print(s), codec=codec)

    print("\n" + "="*70)
    print("Raw Paths, formatted: _PLUGIN.guid, path")
    print("USAGE EXAMPLE: rom.path.combine(_PLUGIN.guid, 'GUI\\\\Screens\\\\image')")
    print("="*70)
    for path in manifest_paths:
        path_clean = path.replace('/', '\\').replace('\\', '\\\\')
        print(path_clean)

def get_scale_ratio(path):
    default_scale = {"x":1.0, "y":1.0}
    image_manifest_path = os.path.splitext(path)[0] + ".json"
    if os.path.exists(image_manifest_path):
        with open(image_manifest_path, 'r') as f:
            image_manifest = json.load(f)
        return image_manifest.get("scaleRatio", default_scale)
    return default_scale

def get_hull_from_manifest(path, shrink_ratio):
    default_hull = []
    image_manifest_path = os.path.splitext(path)[0] + ".json"
    if not os.path.exists(image_manifest_path):
        return default_hull
    with open(image_manifest_path, 'r') as f:
        image_manifest = json.load(f)
    hull = image_manifest.get("hull", default_hull)
    if shrink_ratio is None:
        return hull
    if not hull:
        return default_hull

    # Uncenter the saved hull before scaling it into the resized image's pixel coordinates
    try:
        top_left, rect = image_manifest["topLeft"], image_manifest["rect"]
        center_x = top_left["x"] + round(rect["width"] / 2.0)
        center_y = top_left["y"] + round(rect["height"] / 2.0)
    except (KeyError, TypeError) as error:
        raise ValueError(
            f"{path}: --lowres needs topLeft and rect in the source JSON to preserve its hull. "
            "Use --includehulls to regenerate the hull or supply the original trim metadata."
        ) from error

    return [
        {"x": (point["x"] + center_x) / shrink_ratio["x"],
         "y": (point["y"] + center_y) / shrink_ratio["y"]}
        for point in hull
    ]

def get_hull_points(path):
    try:
        import scipy.spatial
    except ImportError as e:
        print("To build hulls, you need the scipy package. Please install it with pip.")

    points = []

    with PIL.Image.open(path) as im:
        width, height = im.size
        for x in range(width):
            for y in range(height):
                a = im.getpixel((x, y))[3]
                if a > 4:
                    points.append((x, y))

    if (len(points)) > 0:
        try:
            hull = scipy.spatial.ConvexHull(points)
        except:
            return [] # Even if there are points this can fail if e.g. all the points are in a line
        vertices = []
        for vertex in hull.vertices:
            x, y = points[vertex]
            vertices.append((x,y))

        return vertices
    else:
        return []

def _is_in_lut_dir(path, source_dir):
    rel_parts = tuple(p.lower() for p in Path(path).relative_to(source_dir).parts[:-1])
    return rel_parts[:1] == ('3d',) or rel_parts[:2] == ('textures', '3d')

def _is_lut_file(path, source_dir):
    name_lower = Path(path).name.lower()
    if name_lower.endswith('.lut.png') or name_lower.endswith('.cube'):
        return True
    if name_lower.endswith('.xnb') and _is_in_lut_dir(path, source_dir):
        return True
    return False

def find_lut_files(source_dir):
    source_path = Path(source_dir)
    lut_files = []
    for path in sorted(source_path.rglob('*')):
        if path.is_symlink():
            if _is_lut_file(path, source_path):
                raise ValueError(f"Refusing to follow symlink for 3D LUT: {str(path)!r}")
            continue
        if not path.is_file():
            continue
        if _is_lut_file(path, source_path):
            lut_files.append(path)
    return lut_files

def find_files(source_dir):
    source_path = Path(source_dir)
    file_list = []
    for path in source_path.rglob('*.png'):
        if _is_in_lut_dir(path, source_path) or path.name.lower().endswith('.lut.png'):
            continue
        file_list.append(path)
    for path in source_path.rglob('*.dds'):
        if _is_in_lut_dir(path, source_path):
            continue
        file_list.append(path)
    return file_list

def transform_atlas(target_dir, basename, filename, namemap, hulls={}, source_dir='', manifest_paths=[], scaleRatioMap = {}, manifestHulls = []):
    with open(filename) as f:
        ptp_atlas = json.load(f)
        frames = ptp_atlas['frames']
        atlas = AtlasEntry()
        atlas.version = 4
        atlas.name = f'bin/Win/Atlases/{os.path.splitext(filename)[0]}'
        atlas.referencedTextureName = atlas.name
        atlas.isReference = True
        atlas.subAtlases = []

        for texture_name in frames:
            frame = frames[texture_name]
            subatlas = {}
            subatlas['name'] = os.path.join(basename, os.path.splitext(os.path.relpath(namemap[texture_name], source_dir))[0])
            manifest_paths.append(subatlas['name'])
            subatlas['topLeft'] = {'x': frame['spriteSourceSize']['x'], 'y': frame['spriteSourceSize']['y']}
            subatlas['scaleRatio'] = scaleRatioMap.get(texture_name, {'x': 1.0, 'y': 1.0 })
            subatlas['originalSize'] = {
                'x': round(frame['sourceSize']['w'] * subatlas['scaleRatio']['x']), 
                'y': round(frame['sourceSize']['h'] * subatlas['scaleRatio']['y'])}
            subatlas['rect'] = {
                'x': frame['frame']['x'],
                'y': frame['frame']['y'],
                'width': frame['frame']['w'],
                'height': frame['frame']['h']
            }
            subatlas['isMulti'] = False
            subatlas['isMip'] = False
            subatlas['isAlpha8'] = False
            subatlas['hull'] = transform_hull(hulls.get(texture_name, []), subatlas['topLeft'], (subatlas['rect']['width'], subatlas['rect']['height']))
            if len(subatlas['hull']) == 0:
                subatlas['hull'] = manifestHulls.get(texture_name, [])
            atlas.subAtlases.append(subatlas)

    atlas.export_file(f'{os.path.splitext(filename)[0]}.atlas.json')

    os.rename(f'{os.path.splitext(filename)[0]}.atlas.json', os.path.join(target_dir, "manifest", f'{os.path.splitext(filename)[0]}.atlas.json'))
    return atlas

def transform_hull(hull, topLeft, size):
    # There are two transforms to do. First, we need to subtract the topLeft offset values
    # to account for the shifting of the hull as the result of that.
    # Then, we need to subtract half the width and height from x and y of each point because
    # the hull values appear to be designed to be such that 0,0 is the center of the image, not
    # the top-left like most coordinate systems

    def transform_point(point):
        x = point[0] - topLeft['x'] - round(size[0]/2.0)
        y = point[1] - topLeft['y'] - round(size[1]/2.0)
        return {'x': round(x), 'y': round(y)}

    new_hull = []
    for point in hull:
        new_hull.append(transform_point(point))

    return new_hull
