import copy

from infini_local.pipelines.context.graph_immediates import inline_graph_immediates


def test_inline_literals_keep_storage_reads_edges_and_control_namespaces():
    values = {
        "101": ["const", -3, [], 100],
        "102": ["ldc.r4", -0.0, [], 100],
        "103": ["ldc.r8", 1.25, [], 100],
        "104": ["written_or_address_exposed_argument", 0, [], 100],
        "109": ["ldarg", 1, [], 100],
        "105": ["const", 9, [], 100],
        "106": ["const", 0, [], 100],
        "107": ["const", 5, [], 100],
        "108": ["const", 1, [], 100],
        "120": ["call", {"member": 0}, ["101", "102", "103", "104", "109"], 100],
        "121": ["ret", None, ["105", "106", "107", "108"], 200],
    }
    # Pay the guide once in a sufficiently large graph.
    for i in range(130, 170):
        values[str(i)] = ["const", -2147483648, [], 100]
        values["120"][2].append(str(i))
    graph = {"source": "parent_reachable_compiled_source_graph", "version": 1,
             "nodes": [{"id": 0, "values": values, "statements": ["120", "121"],
                        "blocks": [[100, [200], 106, []]],
                        "possibleLocalWrites": {"107": ["108"]}}],
             "edges": [{"from": 0, "at": 120, "context": ["105"]}]}
    original = copy.deepcopy(graph)
    inline_graph_immediates(graph)
    node = graph["nodes"][0]
    assert set(node["values"]) == {"104", "105", "106", "107", "108", "120", "121"}
    assert node["values"]["120"][2][:5] == [-3, ["ldc.r4", -0.0], ["ldc.r8", 1.25], "104", ["ldarg", 1, "109"]]
    assert str(node["values"]["120"][2][1][1]) == "-0.0"
    assert node["values"]["121"] == original["nodes"][0]["values"]["121"]
    assert graph["edges"] == original["edges"]
    assert node["blocks"] == original["nodes"][0]["blocks"]
    assert node["possibleLocalWrites"] == original["nodes"][0]["possibleLocalWrites"]
    assert values == original["nodes"][0]["values"]


def test_unknown_edge_or_node_shape_is_not_projected():
    from infini_local.pipelines.context.graph_immediates import _inline
    assert _inline({"10": ["const", 1, [], 2], "20": ["return", None, ["10"], 3]}, set()) is None
    assert _inline({"10": ["const", True, [], 2], "20": ["return", None, ["10"], 2]}, set()) is None
    assert _inline({"10": ["const", 1, [], 2, "future qualifier"]}, set()) is None


def test_literal_plan_counts_actual_json_savings():
    import json
    from infini_local.pipelines.context.graph_immediates import _inline
    rows = {
        "101": ["ldarg", 1, [], 100],
        "102": ["const", -2147483648, [], 100],
        "103": ["ldc.r4", -0.0, [], 100],
        "120": ["call", {"member": 0}, ["101", "102", "103", "103"], 100],
    }
    projected, saved = _inline(rows, set())
    compact = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    assert saved == len(compact(rows)) - len(compact(projected))
    assert projected["120"][2][2:] == [["ldc.r4", -0.0], ["ldc.r4", -0.0]]


def test_single_use_expression_keeps_live_read_site_float_precision_and_operand_order():
    import json
    from infini_local.pipelines.context.graph_immediates import _inline, known_graph_operand

    rows = {
        "101": ["ldarg", 0, [], 100],
        "105": ["ldfld", {"member": 7}, ["101"], 100],
        "112": ["ldc.r4", 0.9, [], 100],
        "118": ["mul", None, ["112", "105"], 100],
        "120": ["conv.r8", None, ["118"], 100],
        "133": ["stfld", {"member": 8}, ["101", "120"], 100],
    }
    projected, saved = _inline(rows, {"133"})
    assert set(projected) == {"133"}
    assert projected["133"][2] == [
        ["ldarg", 0, "101"],
        ["conv.r8", ["mul", ["ldc.r4", 0.9], ["ldfld", 7, ["ldarg", 0, "101"], "105"]]],
    ]
    assert all(known_graph_operand(term) for term in projected["133"][2])
    compact = lambda value: json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    assert saved == len(compact(rows)) - len(compact(projected))
    assert _inline(rows, {"133"}, fold_expressions=False)[0]["105"] == [
        "ldfld", {"member": 7}, [["ldarg", 0, "101"]], 100,
    ]


def test_checked_ops_shared_reads_and_cross_block_moves_stay_at_named_rows():
    from infini_local.pipelines.context.graph_immediates import _inline
    rows = {
        "101": ["ldarg", 0, [], 100],
        "105": ["ldfld", {"member": 7}, ["101"], 100],
        "110": ["const", -2147483648, [], 100],
        "112": ["add.ovf", None, ["105", "110"], 100],
        "113": ["neg", None, ["105"], 100],
        "133": ["call", {"member": 8}, ["112", "113"], 131],
    }
    projected, _ = _inline(rows, {"133"})
    assert set(projected) == {"105", "112", "113", "133"}
    assert projected["112"][0:3] == ["add.ovf", None, ["105", -2147483648]]
    assert projected["113"][2] == ["105"]
    assert projected["133"] == rows["133"]
