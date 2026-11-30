"""Generation facts recovered from a stored ComfyUI graph.

ComfyUI embeds two documents in everything it renders: the API prompt, where a
node is addressed by its id, and the editor graph, where nodes and links are
lists. The prompt form is the authoritative one, but many custom save nodes embed
only the editor graph, so both are read the same way: find the node that feeds the
sampler and take the text it was wired to. Prompts produced at run time (an LLM
node upstream, for example) have no literal in the file and are left out rather
than guessed.

Workflows assembled out of subgraphs keep their sampler inside the subgraph
definition, while the text lives on the node that instantiates it, so a pin of a
subgraph is resolved back to the widget of that instance.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable

#: how far to follow links before giving up on a wired prompt
_MAX_HOPS = 8
#: input and widget names that can carry a prompt string
_TEXT_NAMES = ("text", "value", "string", "source", "prompt")
_MODEL_NAMES = ("ckpt_name", "unet_name", "checkpoint_name", "model_name")
#: a node is free to name an input "checkpoint_name" for something else, so a
#: model is only accepted when it looks like a stored file
_MODEL_SUFFIXES = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".onnx", ".gguf", ".safetensors")
#: graph widget/input name -> GraphFacts attribute
_PARAM_NAMES = {
    "seed": "seed",
    "noise_seed": "seed",
    "steps": "steps",
    "cfg": "cfg_scale",
    "cfg_scale": "cfg_scale",
    "sampler_name": "sampler",
    "sampler": "sampler",
    "scheduler": "scheduler",
}


@dataclass
class GraphFacts:
    """What one stored graph says about the run that produced a material."""

    prompt: str = ""
    negative_prompt: str = ""
    model_name: str = ""
    seed: str = ""
    sampler: str = ""
    scheduler: str = ""
    steps: int | None = None
    cfg_scale: float | None = None
    loras: list[str] = field(default_factory=list)

    def any_fact(self) -> bool:
        return bool(self.prompt or self.negative_prompt or self.model_name or self.seed or self.loras)


def facts(raw: str) -> GraphFacts:
    """Parse either JSON shape of a ComfyUI document; anything else yields nothing."""
    try:
        document = json.loads(raw)
    except json.JSONDecodeError:
        return GraphFacts()
    if not isinstance(document, dict):
        return GraphFacts()
    if isinstance(document.get("nodes"), list):
        return _editor_facts(document)
    return _prompt_facts(document)


# ------------------------------------------------------------- the prompt form
def _prompt_facts(document: dict) -> GraphFacts:
    nodes = {str(key): value for key, value in document.items() if isinstance(value, dict)}
    result = GraphFacts()

    for node in nodes.values():
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        if "positive" in inputs and "negative" in inputs:
            result.prompt = result.prompt or _prompt_text(nodes, inputs.get("positive"), _MAX_HOPS, frozenset())
            result.negative_prompt = result.negative_prompt or _prompt_text(nodes, inputs.get("negative"), _MAX_HOPS, frozenset())
            _take_params(result, inputs)
        _take_loaders(result, inputs)

    if not result.prompt or not result.negative_prompt:
        _classify_text_encoders(_prompt_node_text(nodes), result)
    return result


def _prompt_text(nodes: dict[str, dict], reference: Any, hops: int, seen: frozenset) -> str:
    if isinstance(reference, str):
        return reference.strip()
    if hops <= 0 or not isinstance(reference, (list, tuple)) or not reference:
        return ""
    origin = str(reference[0])
    node = nodes.get(origin)
    if node is None or origin in seen:
        return ""
    inputs = node.get("inputs")
    if not isinstance(inputs, dict):
        return ""
    for name in _TEXT_NAMES:
        if name not in inputs:
            continue
        text = _prompt_text(nodes, inputs[name], hops - 1, seen | {origin})
        if text:
            return text
    return ""


def _prompt_node_text(nodes: dict[str, dict]) -> list[tuple[str, str]]:
    """``(title, text)`` of every non-empty text encoder, for the title heuristic."""
    found: list[tuple[str, str]] = []
    for node in nodes.values():
        if node.get("class_type") != "CLIPTextEncode":
            continue
        text = _prompt_text(nodes, (node.get("inputs") or {}).get("text"), _MAX_HOPS, frozenset())
        if text:
            meta = node.get("_meta") if isinstance(node.get("_meta"), dict) else {}
            found.append((str(meta.get("title") or node.get("title") or ""), text))
    return found


# ------------------------------------------------------------- the editor form
@dataclass
class _Graph:
    """Nodes and links of one graph or subgraph definition, keyed the same way."""

    nodes: dict[Any, dict] = field(default_factory=dict)
    links: dict[Any, tuple] = field(default_factory=dict)
    #: pin of a subgraph -> (widget name on the instance, label)
    pins: dict[Any, tuple[str, ...]] = field(default_factory=dict)
    #: every pin of a subgraph, for the ones a sampler does not name itself
    pin_names: list[tuple[str, ...]] = field(default_factory=list)


def _editor_facts(document: dict) -> GraphFacts:
    graph = _read_graph(document)
    subgraphs = _read_subgraphs(document)
    result = GraphFacts()

    for node in graph.nodes.values():
        inputs = _inputs_of(node)
        widgets = _named_widgets(node)
        if "positive" in inputs and "negative" in inputs:
            result.prompt = result.prompt or _link_text(graph, inputs.get("positive"), _MAX_HOPS, frozenset())
            result.negative_prompt = result.negative_prompt or _link_text(graph, inputs.get("negative"), _MAX_HOPS, frozenset())
            _take_params(result, widgets)
        subgraph = subgraphs.get(str(node.get("type")))
        if subgraph is not None:
            text = _subgraph_prompts(subgraphs, str(node.get("type")), node, _MAX_HOPS)
            result.prompt = result.prompt or text[0]
            result.negative_prompt = result.negative_prompt or text[1]
            # the instance holds what the user set, the definition only defaults
            _take_params(result, widgets)
            _take_params(result, _named_widgets(_sampler_node(subgraph) or {}))
        _take_loaders(result, widgets)

    if not result.prompt or not result.negative_prompt:
        _classify_text_encoders(_editor_node_text(graph), result)
    return result


def _read_graph(document: dict) -> _Graph:
    graph = _Graph()
    for node in document.get("nodes") or []:
        if isinstance(node, dict) and node.get("id") is not None:
            graph.nodes[node["id"]] = node
    for link in document.get("links") or []:
        endpoints = _endpoints(link)
        if endpoints:
            graph.links[endpoints[0]] = endpoints
    return graph


def _read_subgraphs(document: dict) -> dict[str, _Graph]:
    definitions = document.get("definitions")
    listed = definitions.get("subgraphs") if isinstance(definitions, dict) else None
    found: dict[str, _Graph] = {}
    for definition in listed or []:
        if not isinstance(definition, dict) or definition.get("id") is None:
            continue
        graph = _read_graph(definition)
        for entry in definition.get("inputs") or []:
            if not isinstance(entry, dict):
                continue
            names = tuple(str(name) for name in (entry.get("name"), entry.get("label")) if name)
            if names:
                graph.pin_names.append(names)
            for link_id in entry.get("linkIds") or []:
                graph.pins[link_id] = names
        found[str(definition["id"])] = graph
    return found


def _endpoints(link: Any) -> tuple | None:
    """Normalise the two shapes of a link: a list, or an object with named parts."""
    if isinstance(link, (list, tuple)) and len(link) >= 4:
        return (link[0], link[1], link[3])
    if isinstance(link, dict) and link.get("id") is not None:
        return (link["id"], link.get("origin_id"), link.get("target_id"))
    return None


def _inputs_of(node: dict) -> dict[str, Any]:
    inputs: dict[str, Any] = {}
    for entry in node.get("inputs") or []:
        if isinstance(entry, dict) and entry.get("name"):
            inputs[str(entry["name"])] = entry.get("link")
    return inputs


def _sampler_node(graph: _Graph) -> dict | None:
    for node in graph.nodes.values():
        inputs = _inputs_of(node)
        if "positive" in inputs and "negative" in inputs:
            return node
    return None


def _subgraph_prompts(subgraphs: dict[str, _Graph], sub_id: str, instance: dict, hops: int) -> tuple[str, str]:
    """Resolve the sampler of a subgraph against the widgets of its instance."""
    graph = subgraphs.get(sub_id)
    if graph is None or hops <= 0:
        return ("", "")
    sampler = _sampler_node(graph)
    inputs = _inputs_of(sampler) if sampler else {}

    def pin_literal(link_id: Any) -> str:
        return _pin_text(graph, instance, link_id)

    found: list[str] = []
    for want in ("positive", "negative"):
        text = _link_text(graph, inputs.get(want), hops, frozenset(), pin_literal)
        # a packaged sampler often names its pins "positive_prompt" instead
        text = text or _pin_by_name(graph, instance, want) or _nested_prompt(subgraphs, sub_id, want, hops - 1)
        found.append(text)
    return (found[0], found[1])


def _pin_by_name(graph: _Graph, instance: dict, want: str) -> str:
    for names in graph.pin_names:
        if not any(want in _normalized(name) for name in names):
            continue
        for name in names:
            value = _named_widgets(instance).get(name)
            if isinstance(value, str) and value.strip():
                return value.strip()
    return ""


def _nested_prompt(subgraphs: dict[str, _Graph], sub_id: str, want: str, hops: int) -> str:
    """A subgraph can delegate sampling to a subgraph of its own."""
    graph = subgraphs.get(sub_id)
    if graph is None:
        return ""
    for node in graph.nodes.values():
        nested = subgraphs.get(str(node.get("type")))
        if nested is None or nested is graph:
            continue
        text = _subgraph_prompts(subgraphs, str(node.get("type")), node, hops - 1)
        if text[0] if want == "positive" else text[1]:
            return text[0] if want == "positive" else text[1]
    return ""


def _pin_text(graph: _Graph, instance: dict, link_id: Any) -> str:
    names = graph.pins.get(link_id)
    if not names:
        return ""
    widgets = _named_widgets(instance)
    for name in names:
        value = widgets.get(name)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _link_text(graph: _Graph, link_id: Any, hops: int, seen: frozenset, resolve_pin: Callable[[Any], str] | None = None) -> str:
    if link_id is None or hops <= 0:
        return ""
    if resolve_pin is not None:
        literal = resolve_pin(link_id)
        if literal:
            return literal
    endpoints = graph.links.get(link_id)
    if not endpoints:
        return ""
    return _node_text(graph, graph.nodes.get(endpoints[1]), hops, seen, resolve_pin)


def _node_text(graph: _Graph, node: dict | None, hops: int, seen: frozenset, resolve_pin: Callable[[Any], str] | None = None) -> str:
    if node is None or node.get("id") in seen:
        return ""
    seen = seen | {node.get("id")}
    wired = False
    for name, link in _inputs_of(node).items():
        if name not in _TEXT_NAMES:
            continue
        wired = wired or link is not None
        text = _link_text(graph, link, hops - 1, seen, resolve_pin)
        if text:
            return text
    if wired:
        # the widget of a node whose text arrives over a link is a leftover
        return ""
    return _first_text(_named_widgets(node).values()) or _first_text(_widget_values(node))


def _editor_node_text(graph: _Graph) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for node in graph.nodes.values():
        if node.get("type") != "CLIPTextEncode":
            continue
        text = _node_text(graph, node, _MAX_HOPS, frozenset())
        if text:
            found.append((str(node.get("title") or ""), text))
    return found


def _classify_text_encoders(found: list[tuple[str, str]], result: GraphFacts) -> None:
    """Last resort when nothing is wired to a sampler: read the node titles."""
    positives = [text for title, text in found if "negative" not in title.lower()]
    negatives = [text for title, text in found if "negative" in title.lower()]
    if not result.negative_prompt and negatives:
        result.negative_prompt = negatives[0]
    if not result.prompt and positives:
        result.prompt = max(positives, key=len)


def _named_widgets(node: dict) -> dict[str, Any]:
    """Widget values by name; newer graphs carry them, older ones only a list."""
    named = node.get("widgets_values_named")
    return {str(key): value for key, value in named.items()} if isinstance(named, dict) else {}


def _widget_values(node: dict) -> list[Any]:
    values = node.get("widgets_values")
    if not isinstance(values, list):
        properties = node.get("properties")
        holder = properties.get("Node") if isinstance(properties, dict) else None
        values = holder.get("widget_values") if isinstance(holder, dict) else None
    return values if isinstance(values, list) else []


def _first_text(values: Any) -> str:
    for value in values:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


# ---------------------------------------------------------------- shared bits
def _take_params(result: GraphFacts, values: dict[str, Any]) -> None:
    for name, attribute in _PARAM_NAMES.items():
        value = values.get(name)
        if value is None or isinstance(value, (list, dict)):
            continue
        text = str(value).strip()
        if not text:
            continue
        if attribute == "steps":
            result.steps = result.steps if result.steps is not None else _as_int(text)
        elif attribute == "cfg_scale":
            result.cfg_scale = result.cfg_scale if result.cfg_scale is not None else _as_float(text)
        elif not getattr(result, attribute):
            setattr(result, attribute, text[:120])


def _take_loaders(result: GraphFacts, values: dict[str, Any]) -> None:
    for name in _MODEL_NAMES:
        value = values.get(name)
        if isinstance(value, str) and _looks_like_model(value):
            result.model_name = result.model_name or value.strip()[:120]
    for name, value in values.items():
        if not (name == "lora_name" or (name.startswith("lora") and name.endswith("_name"))):
            continue
        if isinstance(value, str) and value.strip():
            result.loras.append(value.strip()[:120])


def _looks_like_model(text: str) -> bool:
    cleaned = text.strip()
    return bool(cleaned) and (cleaned.lower().endswith(_MODEL_SUFFIXES) or "/" in cleaned or "\\" in cleaned)


def _normalized(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _as_int(text: str) -> int | None:
    try:
        return int(float(text))
    except ValueError:
        return None


def _as_float(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None
