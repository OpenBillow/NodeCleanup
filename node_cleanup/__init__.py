bl_info = {
    "name": "Node Cleanup",
    "author": "OpenBillow",
    "version": (1, 0, 0),
    "blender": (2, 80, 0),
    "location": "Node Editor > Node > Arrange Nodes, Sidebar > Arrange",
    "description": "Compact, low-overlap automatic layout for any node tree, respecting frames; merge duplicate nodes",
    "doc_url": "https://openbillow.com",
    "category": "Node",
}

import bpy

from . import arrange, bundles, dedupe, labels


def _props():
    P = bpy.props
    return {
        "hgap": P.FloatProperty(name="Horizontal Gap", default=60.0, min=10.0, max=500.0,
                                description="Space between columns (widened automatically where links are steep)"),
        "vgap": P.FloatProperty(name="Vertical Gap", default=30.0, min=5.0, max=500.0,
                                description="Space between nodes in a column"),
        "use_reroutes": P.BoolProperty(name="Reroutes", default=False,
                                       description="Route links that skip columns through reroutes so they "
                                                   "go around nodes instead of behind them"),
        "merge_first": P.BoolProperty(name="Merge Duplicates First", default=True,
                                      description="Merge identical nodes before arranging (Ctrl+Z undoes both; "
                                                  "Restore Previous Layout undoes only the arrange)"),
        "remove_reroutes": P.BoolProperty(name="Remove Existing Reroutes", default=True,
                                          description="Dissolve your own unlabelled reroutes before arranging "
                                                      "(reroutes this add-on made are always rebuilt)"),
        "label_links": P.BoolProperty(name="Label Long Links", default=True,
                                      description="With reroutes on, name the source on the reroutes at both "
                                                  "ends of long links"),
        "label_min_length": P.FloatProperty(name="Min Length", default=1200.0, min=100.0, max=100000.0,
                                            description="Label links that travel at least this far sideways"),
        "label_spacing": P.FloatProperty(name="Label Spacing", default=40.0, min=0.0, max=2000.0,
                                         description="Skip a label that would come closer than this to "
                                                     "another label (longest links are labelled first)"),
        "selected_only": P.BoolProperty(name="Selected Only", default=False,
                                        description="Arrange only the selected nodes (and the contents of selected frames)"),
        "include_groups": P.BoolProperty(name="Include Node Groups", default=False,
                                         description="Also arrange the inside of every node group used in this tree"),
        "use_bundles": P.BoolProperty(name="Bundle Long Links", default=False,
                                      description="Blender 5.1+: route several long links into the same node "
                                                  "through one Combine/Separate Bundle pair"),
        "bundle_min_links": P.IntProperty(name="Min Links", default=3, min=2, max=64,
                                          description="Bundle only when at least this many long links go into one node"),
        "bundle_min_span": P.IntProperty(name="Min Columns", default=3, min=2, max=50,
                                         description="A link counts as long when it crosses at least this many columns"),
    }


KEYS = ("hgap", "vgap", "merge_first", "use_reroutes", "label_links", "label_min_length", "label_spacing", "remove_reroutes", "selected_only", "include_groups",
        "use_bundles", "bundle_min_links", "bundle_min_span")

NodeCleanupSettings = type("NodeCleanupSettings", (bpy.types.PropertyGroup,),
                           {"__annotations__": _props()})


def _edit_tree(context):
    sd = context.space_data
    if sd is None or sd.type != "NODE_EDITOR":
        return None
    return sd.edit_tree


def _draw_opts(layout, data, tree=None):
    col = layout.column(align=True)
    col.prop(data, "hgap")
    col.prop(data, "vgap")
    col = layout.column()
    if dedupe.supported(tree):
        col.prop(data, "merge_first")
    col.prop(data, "use_reroutes")
    if data.use_reroutes:
        row = col.row(align=True)
        row.prop(data, "label_links")
        sub = row.row(align=True)
        sub.active = data.label_links
        sub.prop(data, "label_min_length", text="")
        sub = col.row()
        sub.active = data.label_links
        sub.prop(data, "label_spacing")
    col.prop(data, "remove_reroutes")
    col.prop(data, "selected_only")
    col.prop(data, "include_groups")
    if bundles.supported(tree):
        col = layout.column()
        col.prop(data, "use_bundles")
        sub = col.column(align=True)
        sub.active = data.use_bundles
        sub.prop(data, "bundle_min_links")
        sub.prop(data, "bundle_min_span")


class NODE_OT_cleanup_arrange(bpy.types.Operator):
    """Arrange nodes into a compact, readable layout"""
    bl_idname = "node.cleanup_arrange"
    bl_label = "Arrange Nodes"
    bl_options = {"REGISTER", "UNDO"}
    __annotations__ = _props()

    @classmethod
    def poll(cls, context):
        t = _edit_tree(context)
        return t is not None and getattr(t, "library", None) is None

    def invoke(self, context, event):
        s = context.scene.node_cleanup
        for k in KEYS:
            setattr(self, k, getattr(s, k))
        return self.execute(context)

    def draw(self, context):
        _draw_opts(self.layout, self, _edit_tree(context))

    def execute(self, context):
        tree = _edit_tree(context)
        trees = [tree]
        if self.include_groups:
            trees += arrange.group_trees(tree)
        total = {"nodes": 0, "reroutes_added": 0, "bundles": 0, "merged": 0, "labels": 0}
        done = 0
        for t in trees:
            merged = 0
            if self.merge_first:
                merged = dedupe.merge_duplicates(t, self.selected_only and t is tree)
                total["merged"] += merged
            try:
                st = arrange.arrange_tree(t, self.hgap, self.vgap, self.use_reroutes,
                                          self.remove_reroutes, self.selected_only and t is tree,
                                          self.use_bundles, self.bundle_min_links, self.bundle_min_span)
            except RuntimeError as e:
                # arrange_tree has already put the layout back
                msg = str(e)
                if merged:
                    msg += " The %d merged duplicate(s) were kept; Ctrl+Z undoes them." % merged
                self.report({"ERROR"}, msg)
                continue
            done += 1
            for k in total:
                total[k] += st.get(k, 0)
            if self.use_reroutes and self.label_links:
                total["labels"] += labels.label_long_links(t, self.label_min_length, self.label_spacing)
        s = context.scene.node_cleanup
        for k in KEYS:
            if getattr(s, k) != getattr(self, k):
                setattr(s, k, getattr(self, k))
        msg = "Arranged %d nodes in %d tree(s)" % (total["nodes"], done)
        if total["merged"]:
            msg += ", merged %d duplicates" % total["merged"]
        if total["reroutes_added"]:
            msg += ", %d reroutes" % total["reroutes_added"]
        if total["labels"]:
            msg += ", %d labels" % total["labels"]
        if total["bundles"]:
            msg += ", %d bundles" % total["bundles"]
        self.report({"INFO"}, msg)
        return {"FINISHED"}


class NODE_OT_cleanup_restore(bpy.types.Operator):
    """Put the nodes back where they were before the last Arrange Nodes on this tree"""
    bl_idname = "node.cleanup_restore"
    bl_label = "Restore Previous Layout"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return arrange.has_snapshot(_edit_tree(context))

    def execute(self, context):
        if arrange.restore_tree(_edit_tree(context)) == "positions":
            self.report({"WARNING"}, "The tree was rewired after the last Arrange Nodes, so only node "
                                     "positions were restored; links and reroutes were left as they are")
        return {"FINISHED"}


class NODE_OT_cleanup_merge_duplicates(bpy.types.Operator):
    """Merge nodes that do exactly the same thing (same type, settings, values and inputs)"""
    bl_idname = "node.cleanup_merge_duplicates"
    bl_label = "Merge Duplicate Nodes"
    bl_options = {"REGISTER", "UNDO"}
    selected_only: bpy.props.BoolProperty(name="Selected Only", default=False,
                                          description="Only merge selected nodes")
    include_groups: bpy.props.BoolProperty(name="Include Node Groups", default=False,
                                           description="Also merge inside every node group used in this tree")

    @classmethod
    def poll(cls, context):
        t = _edit_tree(context)
        return dedupe.supported(t) and getattr(t, "library", None) is None

    def invoke(self, context, event):
        s = context.scene.node_cleanup
        self.selected_only, self.include_groups = s.selected_only, s.include_groups
        return self.execute(context)

    def execute(self, context):
        tree = _edit_tree(context)
        trees = [tree] + (arrange.group_trees(tree) if self.include_groups else [])
        n = sum(dedupe.merge_duplicates(t, self.selected_only and t is tree) for t in trees)
        self.report({"INFO"}, "Merged %d duplicate node%s" % (n, "" if n == 1 else "s"))
        return {"FINISHED"}


class NODE_OT_cleanup_unbundle(bpy.types.Operator):
    """Remove the bundles Arrange Nodes made in this tree and reconnect the original links"""
    bl_idname = "node.cleanup_unbundle"
    bl_label = "Unbundle"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        t = _edit_tree(context)   # kept cheap: poll runs on every redraw
        return bundles.supported(t) and getattr(t, "library", None) is None

    def execute(self, context):
        tree = _edit_tree(context)
        n = bundles.unbundle(tree)
        if n and arrange.SNAP in tree.keys():
            del tree[arrange.SNAP]
        self.report({"INFO"}, "Removed %d bundle%s" % (n, "" if n == 1 else "s"))
        return {"FINISHED"}


class NODE_PT_cleanup(bpy.types.Panel):
    bl_label = "Arrange Nodes"
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "UI"
    bl_category = "Arrange"

    @classmethod
    def poll(cls, context):
        return _edit_tree(context) is not None

    def draw(self, context):
        layout = self.layout
        _draw_opts(layout, context.scene.node_cleanup, _edit_tree(context))
        col = layout.column(align=True)
        col.scale_y = 1.4
        col.operator(NODE_OT_cleanup_arrange.bl_idname, icon="NODETREE")
        col = layout.column(align=True)
        col.operator(NODE_OT_cleanup_restore.bl_idname, icon="LOOP_BACK")
        layout.separator()
        layout.operator(NODE_OT_cleanup_merge_duplicates.bl_idname, icon="AUTOMERGE_ON")
        if bundles.supported(_edit_tree(context)):
            layout.operator(NODE_OT_cleanup_unbundle.bl_idname, icon="UNLINKED")


def _menu(self, context):
    self.layout.separator()
    self.layout.operator(NODE_OT_cleanup_arrange.bl_idname)
    self.layout.operator(NODE_OT_cleanup_restore.bl_idname)
    self.layout.operator(NODE_OT_cleanup_merge_duplicates.bl_idname)


CLASSES = (NodeCleanupSettings, NODE_OT_cleanup_arrange, NODE_OT_cleanup_restore,
           NODE_OT_cleanup_merge_duplicates, NODE_OT_cleanup_unbundle, NODE_PT_cleanup)


def register():
    for c in CLASSES:
        bpy.utils.register_class(c)
    bpy.types.Scene.node_cleanup = bpy.props.PointerProperty(type=NodeCleanupSettings)
    menu = getattr(bpy.types, "NODE_MT_node", None)
    if menu is not None:
        menu.append(_menu)


def unregister():
    menu = getattr(bpy.types, "NODE_MT_node", None)
    if menu is not None:
        menu.remove(_menu)
    del bpy.types.Scene.node_cleanup
    for c in reversed(CLASSES):
        bpy.utils.unregister_class(c)
