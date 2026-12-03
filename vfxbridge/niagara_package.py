"""Relocate an uncooked, single-asset UE 5.1 Niagara package."""
import base64
import hashlib
import json
import re
import struct
import subprocess
import tempfile
import uuid
from pathlib import Path


def destination(output, original):
    parts = output.resolve().with_suffix("").parts
    roots = [i for i, part in enumerate(parts[:-1]) if part.casefold() == "content"]
    if roots:
        components = parts[roots[-1]+1:]
    elif output.stem == original.rsplit("/", 1)[-1]:
        return original
    else:
        components = ("VFXBridge", output.stem)
    if any(not re.fullmatch(r"\w+", part) for part in components):
        raise ValueError("原生资产的目录名和对象名请使用字母、数字或下划线")
    if components[-1].casefold() == "none":
        raise ValueError("None 是 UE 的空对象名，请选择其他资产名称")
    return "/Game/" + "/".join(components)


def fstring(value):
    if value.isascii():
        encoded = value.encode("ascii") + b"\0"
        return struct.pack("<i", len(encoded)) + encoded
    encoded = (value + "\0").encode("utf-16-le")
    return struct.pack("<i", -(len(encoded)//2)) + encoded


def unique_offset(raw, block):
    offset = raw.find(block)
    if offset < 0 or raw.find(block, offset+1) >= 0:
        raise ValueError("无法唯一定位 UE 资产注册表")
    return offset


def section(raw, export):
    start = export["SerialOffset"]
    return raw[start:start+export["SerialSize"]]


def relocate(raw, info, output, tool, *, payloads=None, registry_strings=None, trailer=None):
    old_path = info["FolderName"]
    new_path = destination(output, old_path)
    if new_path == old_path and payloads is None and registry_strings is None and trailer is None:
        return raw
    if (any(x["AssetPath"]["PackageName"]==old_path for x in info.get("SoftObjectPathList",[])) or info.get("DataResourceOffset",-1)>0
            or info.get("PayloadTocOffset",-1)<=0 or sum(e["bIsAsset"] for e in info["Exports"])!=1):
        raise ValueError("该基底的附加资源或软引用布局尚不能改名，请沿用原始包路径")
    old_name = old_path.rsplit("/", 1)[-1]
    new_name = new_path.rsplit("/", 1)[-1]
    registry = base64.b64decode(info["AssetRegistryData"], validate=True)
    dep_offset, asset_count = struct.unpack_from("<qi", registry)
    old_field = fstring(old_name)
    registry_start = unique_offset(raw, registry)
    dep_relative = dep_offset - registry_start
    if (asset_count != 1 or registry[12:12+len(old_field)] != old_field
            or not 12+len(old_field) <= dep_relative < len(registry)):
        raise ValueError("UE 模板的资产注册表布局与已验证版本不符")
    registry_new = registry[:12] + fstring(new_name) + registry[12+len(old_field):]
    for old,new in (registry_strings or {}).items():
        if registry_new.count(fstring(old))!=1:
            raise ValueError("UE 资产注册表标签不唯一或不存在")
        registry_new=registry_new.replace(fstring(old),fstring(new))
    # The package stores the root object's FName as a name index plus a number.
    # A decimal suffix with leading zeroes is a literal part of the name.
    base_name = new_name
    numbered = re.fullmatch(r"(.+)_(0|[1-9][0-9]{0,9})", new_name)
    if numbered and int(numbered[2]) <= 2147483647:
        if int(numbered[2]) == 2147483647:
            raise ValueError("资产名称的数字后缀超出 UE FName 范围")
        base_name = numbered[1]
    # If that FName is already present, the root export can reuse its index.
    # All graph references to objects in these templates are FPackageIndex values.
    if base_name != old_name and base_name in info["NameMap"]:
        base_name = old_name
    rename = {old_name:base_name, old_path:new_path}
    names = [rename.get(name, name) for name in info["NameMap"]]
    if len({s.casefold() for s in names}) != len({s.casefold() for s in info["NameMap"]}):
        raise ValueError("资产名称与 Niagara 模板中的已有名称冲突")
    exports = []
    bodies=[]
    for index,source in enumerate(info["Exports"]):
        # UAssetAPI's typed JSON codec cannot re-encode every Niagara VM property.
        # Keep every byte of each already-edited export and every FName index.
        export = {k:v for k,v in source.items() if k not in ("ObjectGuid","SerializationControl","Operation")}
        body=(payloads or {}).get(index,section(raw,source))
        bodies.append(body)
        export.update({"$type":"UAssetAPI.ExportTypes.RawExport, UAssetAPI",
                       "Extras":"", "Data":base64.b64encode(body).decode("ascii")})
        if source["bIsAsset"]:
            export["ObjectName"] = new_name
        exports.append(export)
    thumbs = dict(info["Thumbnails"])
    key=next((key for key in thumbs if key.endswith(" "+old_name)),None)
    if key:
        thumbs[key.rsplit(" ",1)[0]+" "+new_name]=thumbs.pop(key)
    stable_id = uuid.uuid5(uuid.NAMESPACE_URL, "vfxbridge:"+new_path)
    old_toc = info["PayloadTocOffset"]
    tail = trailer if trailer is not None else raw[old_toc:]
    revision=hashlib.sha256(registry_new+tail+json.dumps([names,info["Imports"]],sort_keys=True).encode())
    for body in bodies:
        revision.update(body)
    revision_id = uuid.uuid5(stable_id, revision.hexdigest())
    doc = dict(info, NameMap=names, FolderName=new_path, Exports=exports, Thumbnails=thumbs,
               PersistentGuid="{"+str(stable_id).upper()+"}", PackageGuid="{"+str(revision_id).upper()+"}")
    if trailer is not None:
        bulk=base64.b64decode(info["BulkData"])
        prefix=old_toc-(len(raw)-len(bulk))
        doc["BulkData"]=base64.b64encode(bulk[:prefix]+tail).decode("ascii")
    with tempfile.TemporaryDirectory() as directory:
        directory = Path(directory)
        pkg_path = directory/(new_name+".uasset")
        def encode(block,target):
            data_path = target.with_suffix(".json")
            doc["AssetRegistryData"] = base64.b64encode(block).decode("ascii")
            data_path.write_text(json.dumps(doc,ensure_ascii=False),encoding="utf-8")
            subprocess.run([tool,"fromjson",str(data_path),str(target)], check=True, timeout=120, capture_output=True,
                           creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            return target.read_bytes()

        probe = directory/"measure"
        probe.mkdir()
        first = encode(registry_new,probe/pkg_path.name)
        new_start = unique_offset(first,registry_new)
        # These two absolute offsets are opaque to the package header writer.
        new_dependency = new_start + dep_relative + len(registry_new)-len(registry)
        doc["PayloadTocOffset"] = len(first)-len(tail)
        final_registry = struct.pack("<q",new_dependency) + registry_new[8:]
        result = encode(final_registry,pkg_path)
        readback = probe/"decoded.check.json"
        subprocess.run([tool,"tojson",str(pkg_path),str(readback),"VER_UE5_1"],
                       check=True, timeout=120, capture_output=True, creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        decoded = json.loads(readback.read_text(encoding="utf-8-sig"))
    assets = [e["ObjectName"] for e in decoded["Exports"] if e["bIsAsset"]]
    if (assets != [new_name] or decoded["NameMap"] != names or decoded["FolderName"] != new_path
            or decoded["PersistentGuid"] != doc["PersistentGuid"] or decoded["PackageGuid"] != doc["PackageGuid"]
            or decoded["Imports"] != info["Imports"] or decoded["Thumbnails"] != thumbs
            or any(decoded.get(k)!=info.get(k) for k in ("SoftPackageReferenceList","SoftObjectPathList"))
            or len(result) != len(first) or unique_offset(result,final_registry) != new_start
            or decoded["PayloadTocOffset"] != doc["PayloadTocOffset"]
            or result[decoded["PayloadTocOffset"]:] != tail
            or len(decoded["Exports"]) != len(exports)
            or any(section(result,a) != b for a,b in zip(decoded["Exports"],bodies))):
        raise ValueError("改名后的 UE 包未通过资产标识、图数据或封包偏移校验")
    return result
