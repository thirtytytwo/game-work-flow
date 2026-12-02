"""Resolve a sprite renderer through UE material instances and the native FlipBook function."""
from functools import lru_cache
from pathlib import Path
import struct

from .niagara_graph import class_name, props
from .ue_texture import source_png
from .textures import register


# Stable expression input IDs in Engine_MaterialFunctions02/Texturing/FlipBook.
PINS={
    "phase":"A7D39B3E4D633B1FA2F9EC9612ADC264", "rows":"476DDE7A4A1B1ECADC650688AF5DBCC5",
    "columns":"EBC42E164A51DD12863775B2880EC381", "texture":"3AA937424CB2FF50C0BAD2B228A55D4D",
    "clamp":"6B0F069947BFFDEE7344848501D4D731"}


def import_path(doc,index):
    if not isinstance(index,int) or not -len(doc["Imports"])<=index<0:
        return ""
    obj=doc["Imports"][-index-1]
    parent=obj["OuterIndex"]
    return doc["Imports"][-parent-1]["ObjectName"] if -len(doc["Imports"])<=parent<0 else ""


def local_package(root,package):
    if root is None or not package.startswith("/Game/"):
        raise ValueError("无法从当前 Content 目录解析 "+package)
    path=root/(package[6:]+".uasset")
    if not path.resolve().is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError("缺少工程资源 "+package)
    return path


def struct_value(blob,names,key):
    tag=struct.pack("<4i",names.index(key),0,names.index("StructProperty"),0)
    off=blob.find(tag)
    if off<0 or off+49>len(blob):
        return b""
    size=struct.unpack_from("<i",blob,off+16)[0]
    if size<0 or blob[off+48]!=0 or off+49+size>len(blob):
        return b""
    return blob[off+49:off+49+size]


def flipbook(raw,doc):
    exports=doc["Exports"]
    def node(i):
        if not 1<=i<=len(exports):
            raise ValueError("材质缺少有效的表达式连线")
        return exports[i-1]
    def body(e):
        return raw[e["SerialOffset"]:e["SerialOffset"]+e["SerialSize"]]
    def link(blob,field):
        data=struct_value(blob,doc["NameMap"],field)
        return struct.unpack_from("<ii",data) if len(data)>=8 else (0,0)
    editor=next((body(e) for e in exports if class_name(doc,e)=="MaterialEditorOnlyData"),b"")
    fn,output=link(editor,"EmissiveColor")
    call=node(fn)
    data=props(call.get("Data"))
    if output!=0 or import_path(doc,data.get("MaterialFunction"))!="/Engine/Functions/Engine_MaterialFunctions02/Texturing/FlipBook":
        raise ValueError("材质自发光输出使用其他图结构")
    opacity=node(link(editor,"Opacity")[0])
    if class_name(doc,opacity)!="MaterialExpressionMultiply":
        raise ValueError("材质使用独立的透明度表达式")
    inputs=[link(body(opacity),k) for k in ("A","B")]
    if (fn,1) not in inputs or not any(i>0 and s==4 and class_name(doc,node(i))=="MaterialExpressionParticleColor" for i,s in inputs):
        raise ValueError("材质透明度使用其他通道组合")
    edges={}
    for pin,guid in PINS.items():
        packed=struct.pack("<4I",*(int(guid[i:i+8],16) for i in range(0,32,8)))
        blob=body(call)
        pos=blob.find(packed)
        if pos<0 or blob.find(packed,pos+1)>=0:
            raise ValueError("FlipBook 的材质输入布局不支持")
        edges[pin]=link(blob[pos+16:],"Input")
    phase,channel=edges["phase"]
    source=class_name(doc,node(phase))
    if edges["clamp"][0] or channel!=0 or source not in ("MaterialExpressionDynamicParameter","MaterialExpressionParticleRelativeTime"):
        raise ValueError("FlipBook 使用自定义相位或钳制")
    params={}
    for pin in ("columns","rows","texture"):
        e=node(edges[pin][0])
        expected="MaterialExpressionTextureObjectParameter" if pin=="texture" else "MaterialExpressionScalarParameter"
        if class_name(doc,e)!=expected:
            raise ValueError("FlipBook 输入使用额外的表达式")
        p=props(e["Data"])
        params[pin]=(p["ParameterName"],p.get("DefaultValue",1))
    return params,source


@lru_cache(maxsize=12)
def load_png(path,stamp,size,tool):
    from .niagara import package
    return source_png(*package(path,tool))


class Sprites:
    def __init__(self,path,tool,resolve=None):
        self.root=next((p for p in path.resolve().parents if p.name.casefold()=="content"),None)
        self.tool=tool
        self.resolve=resolve
        self.packages={}
        self.textures={}

    def file(self,name):
        if self.resolve and name.startswith("/Game/"):
            return self.resolve("Content/"+name[6:]+".uasset")
        return local_package(self.root,name)

    def package(self,name):
        from .niagara import package
        if name not in self.packages:
            self.packages[name]=package(self.file(name),self.tool)
        return self.packages[name]

    def resolve_material(self,doc,owner,graph,e):
        renderers=[r for r in doc["Exports"] if r["OuterIndex"]==owner and class_name(doc,r)=="NiagaraSpriteRendererProperties"]
        if len(renderers)!=1:
            return
        mat=import_path(doc,props(renderers[0].get("Data")).get("Material"))
        if not mat.startswith("/Game/"):
            return
        try:
            self.material(mat,graph,e)
        except (ValueError,OSError) as exc:
            e["notes"].append(f"材质 {mat} 需复核：{exc}")

    def material(self,name,graph,e):
        scalars,images={},{}
        blend=None
        seen=set()
        while name not in seen:
            seen.add(name)
            raw,doc=self.package(name)
            asset=next(x for x in doc["Exports"] if x["bIsAsset"])
            p=props(asset["Data"])
            kind=class_name(doc,asset)
            if kind=="Material":
                break
            if kind!="MaterialInstanceConstant":
                raise ValueError("引用不是材质或材质实例")
            for key,store in (("ScalarParameterValues",scalars),("TextureParameterValues",images)):
                for v in p.get(key,[]):
                    fields=props(v["Value"])
                    value=fields["ParameterValue"]
                    store.setdefault(props(fields["ParameterInfo"])["Name"],import_path(doc,value) if store is images else float(value))
            overrides=p.get("BasePropertyOverrides",[])
            if blend is None and props(overrides).get("bOverride_BlendMode"):
                blend=next(x.get("EnumValue") for x in overrides if x["Name"]=="BlendMode")
            name=import_path(doc,p.get("Parent"))
        else:
            raise ValueError("材质父级有循环")
        blend=blend or next((x.get("EnumValue") for x in asset["Data"] if x["Name"]=="BlendMode"),None)
        if blend not in ("BLEND_Additive","BLEND_Translucent"):
            raise ValueError("尚未映射此材质混合方式")
        pins,phase_source=flipbook(raw,doc)
        cols,rows=[float(scalars.get(k,default)) for k,default in (pins["columns"],pins["rows"])]
        if not cols.is_integer() or not rows.is_integer() or min(cols,rows)<1:
            raise ValueError("图集行列数无效")
        clock="lifetime"
        if phase_source=="MaterialExpressionDynamicParameter":
            phase=graph.binding("DynamicMaterialParameters.Index 0 Param 1")
            if not phase or phase.name not in ("Particles.Age","Particles.NormalizedAge"):
                raise ValueError("Niagara 的图集相位来自自定义输入")
            clock="seconds" if phase.name=="Particles.Age" else "lifetime"
        path=self.file(images.get(pins["texture"][0],""))
        st=path.stat()
        texture=register(self.textures,load_png(path,st.st_mtime_ns,st.st_size,self.tool))
        e["sprite"]={"texture":texture,"columns":int(cols),"rows":int(rows),"blend":"add" if blend=="BLEND_Additive" else "mix",
                     "clock":clock,"speed":[1,1] if cols*rows>1 else [0,0],"offset":[0,0],"loop":cols*rows>1}
