import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from . import godot, niagara, niagara_base, ue_scene
from .model import merge_drift, validate


def json_text(value):
    return json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)+"\n"


def read(path, select=None, tool=None):
    selected = {select} if isinstance(select,str) else set(select or ())
    suffix = path.suffix.lower()
    if suffix == ".tscn":
        data = godot.extract(path,selected)
    elif suffix in (".prefab", ".unity"):
        from . import unity
        data = unity.extract(path)
    elif suffix == ".uasset":
        data = niagara.extract(path,tool,selected=selected)
    elif suffix in (".t3d",".zip"):
        data = ue_scene.extract(path,tool)
    elif suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    else:
        raise ValueError("输入支持 Godot .tscn、Unity 文本 .prefab/.unity、Niagara .uasset、UE 场景 .t3d/.zip 和 IR JSON")
    if selected and suffix != ".tscn":
        data["emitters"] = [e for e in data["emitters"] if e["name"] in selected]
        missing = selected - {e["name"] for e in data["emitters"]}
        if missing:
            raise ValueError("没有找到指定发射器：" + ", ".join(sorted(missing)))
    return validate(data)


def render(data, target, out, tool=None, base=None):
    if base:
        if target!="ue5" or out.suffix.lower()!=".uasset" or base.suffix.lower()!=".uasset":
            raise ValueError("--base 需要输入原生 Niagara 基底并输出 UE5 .uasset")
        return niagara_base.encode(base,data,out,tool)
    if target == "godot" and out.suffix.lower() == ".tscn":
        return godot.render(data)
    if target == "ue5" and out.suffix.lower() == ".uasset":
        return niagara.native_asset(data,out,tool)
    if target == "ue5" and out.suffix.lower() == ".zip":
        return ue_scene.encode(data,out,tool)
    if target == "ue5" and out.suffix.lower() == ".py":
        spec = copy.deepcopy(data)
        notes = []
        for e in spec["emitters"]:
            e["direction"], e["speed"], e["spread"] = merge_drift(e,notes)
            if e.pop("sprite",None):
                notes.append(f"{e['name']} · 编辑器脚本使用默认材质，原生纹理及材质请用 UE 场景包 .zip 导出")
        spec.pop("textures",None)
        template = Path(__file__).with_name("ue_editor.py.in").read_text(encoding="utf-8")
        return template.replace("__VFX_JSON__",repr(json.dumps(spec,ensure_ascii=True,allow_nan=False))), notes
    raise ValueError("Godot 输出为 .tscn，UE5 支持 .uasset、.zip 场景包及 .py 编辑器脚本")


def write(path, content):
    path.parent.mkdir(parents=True,exist_ok=True)
    data = content if isinstance(content,bytes) else content.encode("utf-8")
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as temp:
        tmp_path=Path(temp.name)
    try:
        tmp_path.write_bytes(data)
        tmp_path.replace(path)
    finally:
        tmp_path.unlink(missing_ok=True)


def main(argv=None):
    cli=argparse.ArgumentParser(prog="python -m vfxbridge",description="跨引擎粒子特效工作台")
    commands=cli.add_subparsers(dest="cmd",required=True)
    studio = commands.add_parser("studio", help="打开图形工作台")
    studio.add_argument("input", type=Path, nargs="?", help="启动时打开的特效")
    for key,description in [("inspect","列出发射器与差异"),("extract","提取可编辑 IR"),
                            ("export","将 IR 写入目标格式"),("convert","直接转换源文件")]:
        p=commands.add_parser(key,help=description)
        p.add_argument("input",type=Path)
        p.add_argument("--select",action="append",help="提取指定路径或名称的发射器，可重复选择多层")
        p.add_argument("--uasset-tool",help="UAssetGUI.exe 路径")
        if key!="inspect":
            p.add_argument("-o","--output",type=Path,required=True)
            p.add_argument("--strict", action="store_true",help="有近似或未映射项时不生成文件")
        if key in ("convert","export"):
            p.add_argument("--to",choices=["ue5","godot"],required=True)
            p.add_argument("--base",type=Path,help="按发射器名把 IR 改动写回现有 Niagara 系统图")
        if key=="inspect":
            p.add_argument("--json",action="store_true",help="输出完整 IR")
    args=cli.parse_args(argv)
    try:
        if args.cmd == "studio":
            try:
                from .studio.window import launch
            except ImportError as exc:
                raise ValueError("图形工作台需要 pip install -r requirements-studio.txt") from exc
            return launch(args.input)
        if args.cmd=="export" and args.input.suffix.lower()!=".json":
            raise ValueError("export 的输入应为 IR JSON")
        data=read(args.input,args.select,args.uasset_tool)
        if args.cmd=="inspect":
            if args.json:
                print(json_text(data),end="")
            else:
                for e in data["emitters"]:
                    print(f"{e['name']}  |  {e['rate']:g}/s  |  bursts={e['bursts']}  |  life={e['lifetime']} s")
                    if sprite:=e.get("sprite"):
                        tex=data["textures"][sprite["texture"]]
                        print(f"  PNG {tex['width']}×{tex['height']}  |  图集 {sprite['columns']}×{sprite['rows']}"
                              f"  |  {sprite['blend']}  |  {sprite['clock']}")
                    for item in e["notes"]:
                        print("  "+item)
            return 0
        base=getattr(args,"base",None)
        if args.output.resolve() in (args.input.resolve(),niagara.SEED.resolve(),niagara.FOUNTAIN.resolve(),niagara.LAYERED.resolve(),
                                     base.resolve() if base else None):
            raise ValueError("请选择独立输出路径，保留源文件和模板")
        if args.cmd=="extract":
            if args.output.suffix.lower()!=".json":
                raise ValueError("IR 输出应使用 .json 扩展名")
            content, notes=json_text(data),[]
        else:
            content, notes=render(data,args.to,args.output,args.uasset_tool,base)
        notes=[f"{e['name']} · {n}" for e in data["emitters"] for n in e["notes"]]+notes
        for n in notes:
            print("~ "+n,file=sys.stderr)
        if notes and args.strict:
            raise ValueError("严格模式检测到转换差异，已取消写入")
        write(args.output,content)
        print(f"{args.output}  ({len(data['emitters'])} 个发射器，{len(notes)} 项差异)")
        return 0
    except (ValueError, KeyError, OSError, subprocess.SubprocessError, OverflowError) as exc:
        print(f"转换失败 · {exc}",file=sys.stderr)
        return 2


if __name__=="__main__":
    sys.exit(main())

