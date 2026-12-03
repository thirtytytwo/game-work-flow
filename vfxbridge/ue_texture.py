"""Read local UE5.1 editor bulk texture source from its package trailer."""
import base64
import ctypes
from functools import lru_cache
import os
from pathlib import Path
import struct
import zlib

from .niagara_graph import class_name, props
from .textures import compact_png, dimensions


@lru_cache(maxsize=1)
def oodle_decoder():
    configured=os.getenv("VFXBRIDGE_OODLE")
    if configured:
        candidates=[Path(configured)]
    else:
        engines=[Path(os.environ["UE_ENGINE_ROOT"])] if "UE_ENGINE_ROOT" in os.environ else []
        program_files = Path(os.getenv("ProgramFiles","C:/Program Files"))
        for parent in (program_files/"Epic Games",program_files/"Unreal",Path("C:/engines")):
            if parent.is_dir():
                engines.extend(sorted(parent.glob("*"),reverse=True))
        candidates=[root/sub/"oo2core_9_win64.dll" for root in engines for sub in (
            "Engine/Binaries/DotNET/UnrealBuildTool","Engine/Binaries/Win64","Binaries/DotNET/UnrealBuildTool")]
    dll=next((p for p in candidates if p.is_file()),None)
    if dll is None:
        raise ValueError("此源纹理使用 Oodle，请设置 VFXBRIDGE_OODLE 指向本机 UE 的 oo2core_9_win64.dll")
    fn=ctypes.CDLL(str(dll.resolve())).OodleLZ_Decompress
    pointer,size,integer=ctypes.c_void_p,ctypes.c_ssize_t,ctypes.c_int
    fn.argtypes=[pointer,size,pointer,size,integer,integer,integer,pointer,size,pointer,pointer,pointer,size,integer]
    fn.restype=size
    return fn


def unpack_buffer(block,expected,identity):
    if len(block)<64:
        raise ValueError("UE 压缩缓冲区缺少头部")
    magic,crc,method,_,_,power,count,raw_size,total=struct.unpack_from(">IIBBBBIQQ",block)
    if magic!=0xb7756362 or total!=len(block) or raw_size!=expected or block[32:52]!=identity:
        raise ValueError("UE 源纹理的负载标识或大小不一致")
    end=64+4*count if method in (3,4) else 64
    if end>len(block) or zlib.crc32(block[8:end])!=crc:
        raise ValueError("UE 源纹理块表校验失败")
    if method==0 and len(block)-64==expected:
        return block[64:]
    if method!=3 or power>30 or count!=(raw_size+(1<<power)-1)>>power:
        raise ValueError("UE 纹理压缩方法或分块布局尚未支持")
    chunks=[]
    cursor=end
    for i,(packed,) in enumerate(struct.iter_unpack(">I",block[64:end])):
        size=min(1<<power,raw_size-i*(1<<power))
        if not 0<packed<=size or cursor+packed>len(block):
            raise ValueError("UE 纹理压缩块长度无效")
        source=block[cursor:cursor+packed]
        if packed==size:
            chunks.append(source)
        else:
            target=ctypes.create_string_buffer(size)
            length=oodle_decoder()(source,packed,target,size,1,0,0,None,0,None,None,None,0,3)
            if length!=size:
                raise ValueError("Oodle 无法解码纹理块")
            chunks.append(target.raw)
        cursor+=packed
    if cursor!=len(block):
        raise ValueError("UE 纹理压缩块总长不符")
    return b"".join(chunks)


def source_png(raw,info):
    tex=next((e for e in info["Exports"] if class_name(info,e)=="Texture2D" and e["bIsAsset"]),None)
    if tex is None:
        raise ValueError("引用的资产没有 Texture2D 源图")
    fields=props(tex["Data"]).get("Source",[])
    source=props(fields)
    compression=next((p.get("EnumValue") for p in fields if p["Name"]=="CompressionFormat"),None)
    if compression!="TSCF_PNG" or source.get("NumSlices")!=1 or source.get("NumMips")!=1:
        raise ValueError("当前支持原图以单层 PNG 保存的未烘焙 Texture2D")
    toc=info["PayloadTocOffset"]
    if not 0<toc<=len(raw)-28:
        raise ValueError("UE 纹理缺少本地负载索引")
    tag,version,header,total,count=struct.unpack_from("<QIIQI",raw,toc)
    if tag!=0xd1c43b2e80a5f697 or version!=2 or header!=28+49*count or toc+header+total>len(raw):
        raise ValueError("UE 纹理负载索引版本或长度不支持")
    ref=base64.b64decode(tex["Extras"],validate=True)
    for i in range(count):
        identity,offset,packed,size,_,_,mode=struct.unpack_from("<20sqQQHHB",raw,toc+28+49*i)
        if mode or identity not in ref:
            continue
        if offset<0 or offset+packed>total or size>source["SizeX"]*source["SizeY"]*8+source["SizeY"]*1024+65536:
            raise ValueError("UE 纹理负载长度无效")
        begin=toc+header+offset
        png=unpack_buffer(raw[begin:begin+packed],size,identity)
        if dimensions(png)!=(source["SizeX"],source["SizeY"]):
            raise ValueError("UE 纹理与 PNG 像素尺寸不符")
        fmt=next((p.get("EnumValue") for p in fields if p["Name"]=="Format"),None)
        return compact_png(png,swap_red_blue=fmt=="TSF_BGRA8")
    raise ValueError("Texture2D 原始像素未存放在本包内")
