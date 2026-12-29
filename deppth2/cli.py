"""Command-line interface for deppth2 functionality"""
import os
import argparse
import sys

from .deppth2 import DEFAULT_GRANNY_MIP_COUNT, list_contents, pack, pack_3d, patch, extract
from .texpacking import build_atlases_hades

def main():
    parser = argparse.ArgumentParser(prog='deppth2', description='Decompress, Extract, Pack for Pyre, Transistor, and Hades')
    subparsers = parser.add_subparsers(help='The action to perform', dest='action')

    # List parser
    list_parser = subparsers.add_parser('list', help='List the entries of a package', aliases=['ls'])
    list_parser.add_argument('path', metavar='path', type=str, help='The path to the package to act on')
    list_parser.add_argument('patterns', metavar='pattern', nargs='*', help='Patterns to search for')
    list_parser.set_defaults(func=cli_list)

    # Extract parser
    extract_parser = subparsers.add_parser('extract', help='Extract assets from a package', aliases=['ex'])
    extract_parser.add_argument('source', metavar='source', type=str, help='The path to extract')
    extract_parser.add_argument('-t', '--target', metavar='target', default='', help='Where to extract the package')
    extract_parser.add_argument('-e', '--entries', nargs='*', metavar='entry', help='One or more entry names to extract')
    extract_parser.add_argument('-s', '--subtextures', action='store_true', default=False, help='Export subtextures instead of full atlases')
    extract_parser.add_argument('--include-mip', action='store_true', default=False, help='Include lower mip levels of textures if available. Only applicable for subtexture extraction')
    extract_parser.add_argument('--lut-format', choices=['xnb', 'png', 'cube'], default='png', help='Export format for Texture3D (0xAA) LUT entries (default: png)')
    extract_parser.set_defaults(func=cli_extract)

    # Pack parser
    pack_parser = subparsers.add_parser('pack', help='Pack assets into a package', aliases=['pk'])
    pack_parser.add_argument('-s', '--source', metavar='source', default='', type=str, help='Path to the folder to pack, default is current folder')
    pack_parser.add_argument('-t', '--target', metavar='target', default='', help='Path of output file')
    pack_parser.add_argument('-e', '--entries', nargs='*', metavar='entry', help='Only pack entries matching these patterns')
    pack_parser.add_argument('-c', '--codec', metavar='codec', default='RGBA', help='Specify the image codec to use for packing, default is RGBA, often used is BC7 because of max chunk size being 32MB')
    pack_parser.set_defaults(func=cli_pack)

    # Patch parser
    patch_parser = subparsers.add_parser('patch', help='Patch a package, replacing or adding entries from patches', aliases=['pt'])
    patch_parser.add_argument('package', metavar='package', type=str, help='The package to patch')
    patch_parser.add_argument('patches', metavar='patches', nargs='*', help='The patches to apply')
    patch_parser.set_defaults(func=cli_patch)

    # Pack textures
    hadespack_parser = subparsers.add_parser('hadespack', help='Format images into an atlas and manifest for packing with deppth2', aliases=['hpk'])
    hadespack_parser.add_argument('-s', '--source', metavar='source', default='MyPackage', type=str, help='The directory to recursively search for images in, default is current folder')
    hadespack_parser.add_argument('-t', '--target', metavar='target', default='ThunderstoreTeamName-MyPackage', help='Filenames created will start with this plus a number')
    hadespack_parser.add_argument('-c', '--codec', metavar='codec', default = "RGBA", help='Specify the image codec to use for packing, default is RGBA, often used is BC7 because of max chunk size being 32MB')
    hadespack_parser.add_argument('-sP', '--skippack', action='store_true', help='Skip automatic packing of images and Manifest using deppth2')
    hadespack_parser.add_argument('-iH', '--includehulls', action='store_true', help='Compute and include hull points in the package')
    hadespack_parser.add_argument('-lR', '--lowres', action='store_true', help='Create lower resolution package, scales down all textures\' dimensions by 1.5 before packing them')
    hadespack_parser.set_defaults(func=cli_hadespack)

    # Pack 3D textures
    hadespack3D_parser = subparsers.add_parser('hadespack-3d', help='Pack 3D model texures', aliases=['hpk-3d'])
    hadespack3D_parser.add_argument('-s', '--source', metavar='source', default='MyPackage', type=str, help='The directory to recursively search for images in, default is current folder')
    hadespack3D_parser.add_argument('-t', '--target', metavar='target', default='ThunderstoreTeamName-MyPackage', help='Model package output path')
    hadespack3D_parser.add_argument('--mip-count', type=int, default=DEFAULT_GRANNY_MIP_COUNT, help='Number of mip levels to generate from each source PNG.')
    hadespack3D_parser.set_defaults(func=cli_hadespack_3d)

    args = parser.parse_args()

    # Print help if no arguments were provided
    if not hasattr(args, 'func'):
        parser.print_help()
        sys.exit(1)

    try:
        args.func(args)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)

def cli_list(args):
    path = args.path
    patterns = args.patterns

    list_contents(path, *patterns, logger=lambda s: print(s))

def cli_extract(args):
    source = args.source
    target = args.target
    entries = args.entries or []
    subtextures = args.subtextures
    include_mip = args.include_mip
    lut_format = args.lut_format

    extract(source, target, *entries, subtextures=subtextures, logger=lambda s: print(s), include_mip=include_mip, lut_format=lut_format)

def cli_pack(args):
    curdir = os.getcwd()
    source = os.path.join(curdir, args.source)
    target = args.target
    entries = args.entries or []
    codec = args.codec

    pack(source, target, *entries, logger=lambda s: print(s), codec=codec)

def cli_hadespack(args):
    source = args.source
    target = args.target
    codec = args.codec
    lowres = args.lowres
    deppth2 = not args.skippack
    hulls = args.includehulls

    build_atlases_hades(source, target, deppth2, hulls, codec=codec, lowres=lowres)

def cli_hadespack_3d(args):
    curdir = os.getcwd()
    source = os.path.join(curdir, args.source)
    target = args.target
    pack_3d(source, target, logger=lambda s: print(s), mip_count=args.mip_count)

def cli_patch(args):
    package = args.package
    patches = args.patches
    patch(package, *patches, logger=lambda s : print(s))