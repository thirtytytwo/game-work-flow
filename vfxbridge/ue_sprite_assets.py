"""Create native UE5.1 sprite textures and materials for the portable scene bundle."""
import base64
import copy
from functools import lru_cache
import hashlib
import io
import json
import posixpath
import re
import struct
import sys
import uuid
import zlib
from pathlib import Path

from . import niagara
from .niagara_package import fstring,relocate,section
from .textures import compact_png,png_bytes

ART=niagara.LAYERED.parent
TEXTURE=ART/"T_Smoke_FlipBook.uasset"
INSTANCE=ART/"M_Smoke_Inst.uasset"
MATERIAL=ART.parent/"CH_10_01_FlipBook/M_FlipBook.uasset"
HASHES={TEXTURE:"49a9f3089ba6ca876c719e33d16fa8bddbeb5e2b5ae261cd7f52c6927b696456",
        INSTANCE:"dec8d684c75f62f82593f2a078e00880507c5ff6d9e777a7ea1ba63bcfaf484e",
        MATERIAL:"eeffcdf236ff22cf8c8a6b1cc59a9f649391218a99df385239e7e9d94c97d54a"}


@lru_cache(maxsize=3)
def template(path,tool,fingerprint):
    if fingerprint!=HASHES[path]:
        raise ValueError("贴图材质模板与固定版本不符")
    return niagara.package(path,tool)


def load(path,tool):
    raw,info=template(path,tool,hashlib.sha256(path.read_bytes()).hexdigest())
    return raw,copy.deepcopy(info)


def b3(data):
    try:
        import blake3
    except ImportError:
        local=niagara.ROOT/".work/texture-deps"
        sys.path.insert(0,str(local))
        try:
            import blake3
        except ImportError as exc:
            raise ValueError("生成 UE Texture2D 需要 blake3，请安装 requirements-textures.txt") from exc
        finally:
            sys.path.remove(str(local))
    return blake3.blake3(data).digest()


def guid(value):
    s=uuid.UUID(value).hex
    return struct.pack("<4I",*(int(s[i:i+8],16) for i in range(0,32,8)))


def new_guid(name):
    return guid(str(uuid.uuid5(uuid.NAMESPACE_URL,"vfxbridge/"+name)))


def mapped(info,mapping):
    info["NameMap"]=[mapping.get(n,n) for n in info["NameMap"]]
    for item in info["Exports"]:
        name=item["ObjectName"]
        base,separator,number=name.rpartition("_")
        item["ObjectName"]=mapping.get(name,mapping[base]+separator+number if base in mapping and number.isdecimal() else name)
    for item in info["Imports"]:
        item["ObjectName"]=mapping.get(item["ObjectName"],item["ObjectName"])
    if info.get("SoftPackageReferenceList"):
        info["SoftPackageReferenceList"]=[mapping.get(p,p) for p in info["SoftPackageReferenceList"]]
    for item in info.get("SoftObjectPathList",[]):
        for field in ("PackageName","AssetName"):
            old=item["AssetPath"][field]
            item["AssetPath"][field]=mapping.get(old,old)


def fname(doc,key):
    return struct.pack("<ii",doc["NameMap"].index(key),0)


def value_offset(data,doc,key,kind,skip=25):
    tag=fname(doc,key)+fname(doc,kind)
    if data.count(tag)!=1:
        raise ValueError("无法唯一定位 UE 材质属性 "+key)
    return data.index(tag)+skip


def object_path(member):
    return "/Game/"+Path(member).with_suffix("").as_posix().removeprefix("Content/")


def texture_asset(png,member,source_member,tool):
    try:
        from PIL import Image
    except ImportError as exc:
        raise ValueError("写入 UE 原生纹理需要 Pillow，请安装 requirements-textures.txt") from exc
    raw,doc=load(TEXTURE,tool)
    with Image.open(io.BytesIO(png)) as opened:
        image=opened.convert("RGBA")
    width,height=image.size
    img=io.BytesIO()
    image.save(img,format="PNG",compress_level=1)
    internal=compact_png(img.getvalue(),swap_red_blue=True)
    digest=b3(internal)
    rawsize=len(internal)
    header=struct.pack(">BBBBIQQ",0,0,0,0,1,rawsize,rawsize+64)+digest
    buffer=struct.pack(">II",0xb7756362,zlib.crc32(header))+header+internal
    toc=doc["PayloadTocOffset"]
    old_id=raw[toc+28:toc+48]
    old_size=struct.unpack_from("<Q",raw,toc+64)[0]
    trailer=struct.pack("<QIIQI20sqQQHHB",0xd1c43b2e80a5f697,2,77,len(buffer),1,digest[:20],0,
                        len(buffer),rawsize,0,0,0)+buffer
    trailer+=struct.pack("<QQI",0x29bFca045138de76,len(trailer)+20,0x9e2a83c1)
    bodies={}
    path=object_path(member)
    lighting=new_guid(path+"/lighting/"+digest.hex())
    original_lighting=None
    registry={}
    for i,e in enumerate(doc["Exports"]):
        blob=section(raw,e)
        kind=niagara.class_name(doc,e)
        if kind=="Texture2D":
            b=bytearray(blob)
            struct.pack_into("<ii",b,value_offset(b,doc,"ImportedSize","StructProperty",49),width,height)
            for k,v in (("SizeX",width),("SizeY",height)):
                struct.pack_into("<i",b,value_offset(b,doc,k,"IntProperty"),v)
            for field,g in (("Id",new_guid(path+"/source/"+digest.hex())),("LightingGuid",lighting)):
                at=value_offset(b,doc,field,"StructProperty",49)
                if field=="LightingGuid":
                    original_lighting=bytes(b[at:at+16])
                b[at:at+16]=g
            old=old_id+struct.pack("<Q",old_size)
            if b.count(old)!=1:
                raise ValueError("Texture2D 源数据标识与包尾不符")
            at=b.index(old)
            b[at-16:at]=new_guid(path+"/bulk")
            b[at:at+28]=digest[:20]+struct.pack("<Q",rawsize)
            blob=bytes(b)
        if kind=="InterchangeAssetImportData":
            count=struct.unpack_from("<i",blob)[0]
            original=blob[4:3+count].decode("ascii")
            meta=json.loads(original)
            meta[0].update(RelativeFilename=posixpath.relpath(source_member,posixpath.dirname(member)),
                           Timestamp="0",FileMD5=hashlib.md5(png).hexdigest())
            updated=json.dumps(meta,ensure_ascii=True,separators=(",",":"))
            registry[original]=updated
            blob=fstring(updated)+blob[4+count:]
        # Interchange also stores its factory node identifier inside a length-tagged map.
        # Preserve its byte length so only the identifier changes.
        for token in set(re.findall(rb"Factory_[ -~]*?T_Smoke_FlipBook\.png",blob)):
            key=(b"Factory_"+digest.hex().encode()+b"_"*len(token))[:len(token)]
            blob=blob.replace(token,key)
        if blob!=section(raw,e):
            bodies[i]=blob
    registry["2048x2048"]=f"{width}x{height}"
    thumb=next(t for k,t in doc["Thumbnails"].items() if k!="$type")
    image.thumbnail((256,256))
    jpeg=io.BytesIO()
    image.convert("RGB").save(jpeg,format="JPEG")
    thumb.update(Width=image.width,Height=-image.height,CompressedImageData=base64.b64encode(jpeg.getvalue()).decode())
    return relocate(raw,doc,Path(member),tool,payloads=bodies,registry_strings=registry,trailer=trailer),original_lighting,lighting


def parent_asset(member,blend,tool):
    raw,doc=load(MATERIAL,tool)
    exports=doc["Exports"]
    root=next(e for e in exports if e["bIsAsset"])
    age=next((i,e) for i,e in enumerate(exports) if niagara.class_name(doc,e)=="MaterialExpressionDynamicParameter")
    color=next(e for e in exports if niagara.class_name(doc,e)=="MaterialExpressionParticleColor")
    def expr_guid(e):
        return guid(niagara.props(e["Data"])["MaterialExpressionGuid"][0]["Value"])
    age_data=section(raw,color).replace(expr_guid(color),expr_guid(age[1]))
    state=guid(niagara.props(root["Data"])["StateId"][0]["Value"])
    root_data=section(raw,root).replace(state,new_guid(object_path(member)+"/state"))
    mode="BLEND_Additive" if blend=="add" else "BLEND_Translucent"
    mapped(doc,{"MaterialExpressionDynamicParameter":"MaterialExpressionParticleRelativeTime","BLEND_Additive":mode})
    bodies={exports.index(root):root_data,age[0]:age_data}
    return relocate(raw,doc,Path(member),tool,payloads=bodies,registry_strings={"BLEND_Additive":mode})


def instance_asset(member,parent,tex,sprite,light_ids,tool):
    raw,doc=load(INSTANCE,tool)
    e=next(e for e in doc["Exports"] if e["bIsAsset"])
    b=bytearray(section(raw,e))
    for param,v in (("Column",sprite["columns"]),("Row",sprite["rows"])):
        name=fname(doc,"Name")+fname(doc,"NameProperty")+struct.pack("<iiB",8,0,0)+fname(doc,param)
        if b.count(name)!=1:
            raise ValueError("材质实例的图集参数不唯一")
        start=b.index(name)+len(name)
        end=b.index(fname(doc,"ParameterValue")+fname(doc,"FloatProperty"),start)
        struct.pack_into("<f",b,end+25,v)
    state=guid(niagara.props(e["Data"])["ParameterStateId"][0]["Value"])
    b=bytes(b).replace(state,new_guid(object_path(member)+"/parameters")).replace(*light_ids)
    old_parent="/Game/CH_10/CH_10_01_FlipBook/M_FlipBook"
    old_texture="/Game/CH_10/CH_10_03_Explosion/T_Smoke_FlipBook"
    mapped(doc,{old_parent:object_path(parent),MATERIAL.stem:Path(parent).stem,
                old_texture:object_path(tex),TEXTURE.stem:Path(tex).stem,
                "BLEND_Additive":"BLEND_Additive" if sprite["blend"]=="add" else "BLEND_Translucent"})
    parent_ref=lambda p:"/Script/Engine.Material'"+p+"."+p.rsplit("/",1)[-1]+"'"
    return relocate(raw,doc,Path(member),tool,payloads={doc["Exports"].index(e):b},
                    registry_strings={parent_ref(old_parent):parent_ref(object_path(parent))})


def bind_system(info,material):
    old="/Niagara/DefaultAssets/DefaultSpriteMaterial"
    item=next(i for i in info["Imports"] if i["ObjectName"]=="DefaultSpriteMaterial" and i["ClassName"]=="Material")
    item["ClassName"]="MaterialInstanceConstant"
    if item["ClassName"] not in info["NameMap"]:
        info["NameMap"].append(item["ClassName"])
    mapped(info,{old:object_path(material),"DefaultSpriteMaterial":Path(material).stem})


class BundleSprites:
    def __init__(self,library,directory,add,tool):
        self.library=library
        self.directory="Content/"+directory+"/Art/"
        self.add=add
        self.tool=niagara.decoder(tool)
        self.textures={}
        self.parents={}
        self.instances={}

    def material(self,sprite):
        key=sprite["texture"]
        if key not in self.textures:
            tex=self.directory+"T_"+key+".uasset"
            src="SourceArt/VFXBridge/"+key+".png"
            png=png_bytes(key,self.library[key])
            native,old,new=texture_asset(png,tex,src,self.tool)
            self.add(src,png)
            self.add(tex,native)
            self.textures[key]=(tex,(old,new))
        tex,lights=self.textures[key]
        blend=sprite["blend"]
        if blend not in ("add","mix"):
            raise ValueError("原生场景包的面片材质支持普通透明和加法混合")
        if blend not in self.parents:
            path=self.directory+"M_"+blend+".uasset"
            self.add(path,parent_asset(path,blend,self.tool))
            self.parents[blend]=path
        signature=(key,blend,sprite["columns"],sprite["rows"])
        if signature not in self.instances:
            path=self.directory+f"MI_{len(self.instances)+1:03d}"+".uasset"
            self.add(path,instance_asset(path,self.parents[blend],tex,sprite,lights,self.tool))
            self.instances[signature]=path
        return self.instances[signature]
