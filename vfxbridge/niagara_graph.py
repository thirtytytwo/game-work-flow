"""Resolve UE 5.1 editor pin references within one Niagara graph."""
from dataclasses import dataclass
import re
import struct


def props(data):
    if not isinstance(data, list):
        return {}
    return {item["Name"]: item["Value"] for item in data if "Value" in item}


def class_name(info, export):
    index = export["ClassIndex"]
    return info["Imports"][-index - 1]["ObjectName"] if index < 0 else ""


@dataclass
class Pin:
    owner: int
    name: str
    reference: bytes
    body: bytes


class Graph:
    def __init__(self, info, raw, owner):
        self.pins = []
        self.function_names = {}
        self.scripts = {}
        self.kinds = {}
        self.exports = info["Exports"]
        names = info["NameMap"]
        for index, node in enumerate(self.exports, 1):
            kind = class_name(info, node)
            if not kind.startswith("NiagaraNode"):
                continue
            parent = node["OuterIndex"]
            if not self.belongs_to(info, parent, owner):
                continue
            self.kinds[index] = kind
            pos = node["SerialOffset"]
            blob = raw[pos:pos + node["SerialSize"]]
            if kind == "NiagaraNodeFunctionCall":
                data = props(node.get("Data"))
                alias = data.get("FunctionDisplayName")
                script = data.get("FunctionScript")
                # UAssetAPI leaves some node bodies opaque. Read only the two tagged
                # fields we need, checking type and reference before accepting either.
                if alias is None:
                    value = self.tagged_field(blob, names, "FunctionDisplayName", "StrProperty")
                    if len(value) > 4:
                        length = struct.unpack_from("<i", value)[0]
                        if length > 0 and 4 + length == len(value) and value.endswith(b"\0"):
                            alias = value[4:-1].decode("utf-8", errors="replace")
                if script is None:
                    value = self.tagged_field(blob, names, "FunctionScript", "ObjectProperty")
                    if len(value) == 4:
                        script = struct.unpack("<i", value)[0]
                if alias and isinstance(script, int) and -len(info["Imports"]) <= script < 0:
                    self.function_names[index] = alias
                    self.scripts[index] = info["Imports"][-script - 1]["ObjectName"]

            # An owning pin serializes the non-null (export, GUID) reference, then
            # repeats the same (export, GUID) before PinName. Linked pins only have
            # the first pair. This bounds each native record independently of FText.
            owner_bytes = re.escape(struct.pack("<i", index))
            pattern = rb"\x00{4}" + owner_bytes + rb"(.{16})" + owner_bytes + rb"\1"
            records = []
            for match in re.finditer(pattern, blob, flags=re.S):
                if match.end() + 8 > len(blob) or not any(match[1]):
                    continue
                name, suffix = struct.unpack_from("<ii", blob, match.end())
                if 0 <= name < len(names) and suffix >= 0:
                    text = names[name] + (f"_{suffix-1}" if suffix else "")
                    records.append((match, text))
            for j, (match, name) in enumerate(records):
                end = records[j+1][0].start() if j+1 < len(records) else len(blob)
                ref = struct.pack("<ii", 0, index) + match[1]
                self.pins.append(Pin(index, name, ref, blob[match.end():end]))

    @staticmethod
    def belongs_to(info, parent, owner):
        seen = set()
        while 0 < parent <= len(info["Exports"]) and parent not in seen:
            if parent == owner:
                return True
            seen.add(parent)
            node = info["Exports"][parent-1]
            if class_name(info, node) in ("NiagaraSystem", "NiagaraEmitter"):
                break
            parent = node["OuterIndex"]
        return False

    @staticmethod
    def tagged_field(blob, names, field, kind):
        if field not in names or kind not in names:
            return b""
        tag = struct.pack("<iiii", names.index(field), 0, names.index(kind), 0)
        at = blob.find(tag)
        if at < 0 or at + 25 > len(blob):
            return b""
        length, array_index, has_guid = struct.unpack_from("<iiB", blob, at + 16)
        if array_index or has_guid or length < 0 or at + 25 + length > len(blob):
            return b""
        return blob[at + 25:at + 25 + length]

    def enum(self, module, name):
        for pin in self.pins:
            if self.function_names.get(pin.owner) == module and pin.name == name:
                value = re.match(rb"NewEnumerator(\d+)\x00", pin.body[99:])
                if value:
                    return int(value[1])
        return None

    def boolean(self, module, name):
        for pin in self.pins:
            if self.function_names.get(pin.owner) == module and pin.name == name:
                for value in (b"true", b"false"):
                    if pin.body[99:].startswith(value+b"\0"):
                        return value == b"true"
        return None

    def binding(self, name):
        """Resolve an override only when both serialized pins refer to one another."""
        hits = []
        for pin in self.pins:
            if self.kinds[pin.owner] != "NiagaraNodeParameterMapSet" or pin.name != name:
                continue
            for other in self.pins:
                if other.owner != pin.owner and other.reference in pin.body and pin.reference in other.body:
                    hits.append(other)
        return hits[0] if len(hits) == 1 else None

    def dynamic(self, name, script):
        pin = self.binding(name)
        if pin and self.scripts.get(pin.owner) == script:
            return self.function_names[pin.owner]
        return None

