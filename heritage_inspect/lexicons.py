"""构件类型词典、变化触发词表与属性词表的加载与版本管理。"""

import json
import os


def _read_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def load_trigger_lexicon(lexicon_dir, version):
    path = os.path.join(lexicon_dir, "trigger_{}.json".format(version))
    data = _read_json(path)
    data["path"] = path
    return data


def load_component_lexicon(lexicon_dir, version):
    path = os.path.join(lexicon_dir, "component_{}.json".format(version))
    data = _read_json(path)
    data["path"] = path
    return data


def load_attribute_terms(lexicon_dir, version):
    path = os.path.join(lexicon_dir, "attribute_terms_{}.json".format(version))
    data = _read_json(path)
    data["path"] = path
    return data


def load_instances(sample_dir):
    path = os.path.join(sample_dir, "component_instances.json")
    data = _read_json(path)
    data["path"] = path
    return data


def load_annotation(sample_dir, record_id):
    path = os.path.join(sample_dir, "records", record_id + ".annotation.json")
    if not os.path.exists(path):
        return None
    return _read_json(path)


def list_records(sample_dir):
    records_dir = os.path.join(sample_dir, "records")
    record_ids = []
    for name in sorted(os.listdir(records_dir)):
        if name.endswith(".txt"):
            record_ids.append(name[:-4])
    return record_ids


def flatten_trigger_entries(trigger_lexicon):
    """把按类型组织的触发词条目展开为统一列表，并保留类型与来源。"""
    entries = []
    for type_bucket in trigger_lexicon["change_types"]:
        change_type = type_bucket["type"]
        for entry in type_bucket["entries"]:
            if isinstance(entry, str):
                entries.append(
                    {
                        "surface": entry,
                        "mode": "literal",
                        "type": change_type,
                        "source": "direct",
                        "priority": 100,
                    }
                )
            else:
                flattened = dict(entry)
                flattened.setdefault("mode", "literal")
                flattened["type"] = change_type
                flattened.setdefault("source", "synonym_rule")
                flattened.setdefault("priority", 100)
                entries.append(flattened)
    return entries


def component_type_index(component_lexicon):
    """以类型名与全部别名为键建立构件类型索引。"""
    index = {}
    for type_entry in component_lexicon["component_types"]:
        names = [type_entry["type_name"]] + list(type_entry.get("aliases", []))
        for name in names:
            index[name] = type_entry
    return index
