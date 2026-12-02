"""Portable PNG resources and Godot's lossless PortableCompressedTexture2D."""
import base64
import hashlib
import re
import struct
import zlib


PNG = b"\x89PNG\r\n\x1a\n"


def dimensions(data):
    if len(data)<33 or not data.startswith(PNG) or data[8:16]!=b"\0\0\0\rIHDR":
        raise ValueError("纹理需要有效的 PNG 图像")
    w,h = struct.unpack_from(">II",data,16)
    if not w or not h:
        raise ValueError("PNG 尺寸为空")
    return w,h


def compact_png(data,swap_red_blue=False):
    """Recompress scanlines without changing filters, palettes, samples or color tags."""
    w,h = dimensions(data)
    before, after, pixels = [],[],[]
    p=8
    while p+12<=len(data):
        size,kind=struct.unpack_from(">I4s",data,p)
        end=p+12+size
        if end>len(data) or zlib.crc32(data[p+4:end-4])!=struct.unpack_from(">I",data,end-4)[0]:
            raise ValueError("PNG 数据块校验失败")
        if kind==b"IDAT":
            pixels.append(data[p+8:end-4])
        else:
            (after if pixels else before).append(data[p:end])
        p=end
        if kind==b"IEND":
            break
    if not pixels or p!=len(data) or kind!=b"IEND":
        raise ValueError("PNG 图像数据不完整")
    decoder=zlib.decompressobj()
    scanlines=decoder.decompress(b"".join(pixels), h*(w*8+8)+128)
    if not decoder.eof or decoder.unused_data:
        raise ValueError("PNG 像素数据长度无效")
    if swap_red_blue:
        channels={2:3,6:4}.get(data[25])
        if data[24]!=8 or not channels or data[28]!=0 or len(scanlines)!=(w*channels+1)*h:
            raise ValueError("UE BGRA8 通道校正需要非隔行的 RGB8 或 RGBA8 源图")
        # PNG predictors operate independently per channel. Permuting the filtered
        # samples also permutes the decoded channels, without changing the filter.
        scanlines=bytearray(scanlines)
        stride=w*channels+1
        for start in range(1,len(scanlines),stride):
            r=slice(start,start+stride-1,channels)
            b=slice(start+2,start+stride-1,channels)
            scanlines[r],scanlines[b]=scanlines[b],scanlines[r]
    packed=zlib.compress(scanlines,6)
    chunk=b"IDAT"+packed
    new=PNG+b"".join(before)+struct.pack(">I",len(packed))+chunk+struct.pack(">I",zlib.crc32(chunk))+b"".join(after)
    return new if swap_red_blue or len(new)<len(data) else data


def register(library,png):
    width,height=dimensions(png)
    key=hashlib.sha256(png).hexdigest()
    if key not in library:
        library[key]={"width":width,"height":height,"png_base64":base64.b64encode(png).decode("ascii")}
    return key


def png_bytes(key,record):
    if not isinstance(record,dict) or not isinstance(record.get("png_base64"),str):
        raise ValueError("纹理表需要嵌入 PNG 数据")
    data=base64.b64decode(record["png_base64"],validate=True)
    if hashlib.sha256(data).hexdigest()!=key or dimensions(data)!=(record.get("width"),record.get("height")):
        raise ValueError("纹理内容、尺寸与 SHA-256 标识不一致")
    return data


def godot_data(key,texture):
    png=png_bytes(key,texture)
    # Lossless mode, PNG format, RGBA8 image format and one mip level.
    header=struct.pack("<HH5I",0,2,5,1,texture["width"],texture["height"],len(png)+4)
    return 'PackedByteArray("'+base64.b64encode(header+b"PNG "+png).decode("ascii")+'")'


def from_godot(value):
    match=re.fullmatch(r'PackedByteArray\("([A-Za-z0-9+/=]+)"\)',value)
    if match:
        blob=base64.b64decode(match[1],validate=True)
    elif value.startswith("PackedByteArray(") and value.endswith(")"):
        blob=bytes(map(int,value[16:-1].split(",")))
    else:
        raise ValueError("无法读取 Godot 内嵌纹理的字节格式")
    if len(blob)<24:
        raise ValueError("Godot 内嵌纹理数据不完整")
    mode,kind,fmt,mips,w,h,size=struct.unpack_from("<HH5I",blob)
    if (mode!=0 or kind!=2 or mips!=1 or size!=len(blob)-24 or blob[24:28]!=b"PNG "
            or dimensions(blob[28:])!=(w,h)):
        raise ValueError("当前支持单层 PNG 的 PortableCompressedTexture2D")
    return blob[28:]
