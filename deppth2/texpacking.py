from pathlib import Path
from .utils import requires
from deppth2.entries import AtlasEntry

import json, os, shutil, re, tempfile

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
    img = PIL.Image.open(image_path)
    original_size = img.size
    new_size = (round(original_size[0]/ratio), round(original_size[1]/ratio))
    img = img.resize(new_size, PIL.Image.Resampling.LANCZOS)
    img.save(image_path)
    actual_ratio = {
        "x": original_size[0]/new_size[0],
        "y": original_size[1]/new_size[1],
    }
    return actual_ratio, img.size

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
        codex (str, optional): the codec in which to encode the textures. Supported codecs: 'RGBA', 'BC7'.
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

    if os.path.isdir(target_dir) == True:
        print(f"Target directory {target_dir} already exists, deleting it.")
        shutil.rmtree(target_dir)
    os.mkdir(target_dir)
    os.mkdir(os.path.join(target_dir, "manifest"))
    os.mkdir(os.path.join(target_dir, "textures"))
    os.mkdir(os.path.join(target_dir, "textures", "atlases"))

    files = find_files(source_dir)
    hulls = {}
    namemap = {}
    scaleRatioMap = {}
    manifestHulls = {}

    temp_dir = tempfile.mkdtemp()
    temp_name_mapping = {}
    temp_files = []

    for file_path in files:
        rel_path = os.path.relpath(file_path, source_dir)

        # Build hulls for each image so we can store them later
        if include_hulls:
            hulls[rel_path] = get_hull_points(file_path)
        else:
            hulls[rel_path] = []
        namemap[rel_path] = str(file_path)

        scaleRatioMap[rel_path] = get_scale_ratio(file_path)
        manifestHulls[rel_path] = get_hull_from_manifest(file_path)

    # Create temporary images with unique names for PyTexturePacker to not override when creating the json file
    for rel_path, original_path in namemap.items():
        temp_filename = f"img_{len(temp_files)}.png"
        temp_path = os.path.join(temp_dir, temp_filename)

        shutil.copy2(original_path, temp_path)
        if lowres:
            shrink_ratio, new_size = shrink_image(temp_path)
            scaleRatioMap[rel_path]["x"] *= shrink_ratio["x"]
            scaleRatioMap[rel_path]["y"] *= shrink_ratio["y"]
        temp_files.append(temp_path)
        temp_name_mapping[temp_filename] = rel_path

    packer = PyTexturePacker.Packer.create(max_width=4096, max_height=4096, bg_color=0x00000000, atlas_format='json',
        enable_rotated=False, trim_mode=1, border_padding=0, shape_padding=1)
    packer.pack(temp_files, f'{basename}%d')#use temp instead

    # Now, loop through the atlases made and transform them to be the right format
    index = 0
    atlases = []
    manifest_paths = [] # Manifest Path Start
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

    shutil.rmtree(temp_dir)

def get_scale_ratio(path):
    default_scale = {"x":1.0, "y":1.0}
    image_manifest_path = os.path.splitext(path)[0] + ".json"
    if os.path.exists(image_manifest_path):
        with open(image_manifest_path, 'r') as f:
            image_manifest = json.load(f)
        return image_manifest.get("scaleRatio", default_scale)
    return default_scale

def get_hull_from_manifest(path):
    default_hull = []
    image_manifest_path = os.path.splitext(path)[0] + ".json"
    if os.path.exists(image_manifest_path):
        with open(image_manifest_path, 'r') as f:
            image_manifest = json.load(f)
        return image_manifest.get("hull", default_hull)
    return default_hull

def get_hull_points(path):
    try:
        import scipy.spatial
    except ImportError as e:
        print("To build hulls, you need the scipy package. Please install it with pip.")

    im = PIL.Image.open(path)
    points = []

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

def find_files(source_dir):
    file_list = []
    for path in Path(source_dir).rglob('*.png'):
        file_list.append(path)
    for path in Path(source_dir).rglob('*.dds'):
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
        return {'x': x, 'y': y}

    new_hull = []
    for point in hull:
        new_hull.append(transform_point(point))

    return new_hull
