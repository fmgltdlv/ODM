# Run inside WebODM by the "setup" service: adds the ODM-o node and a preset.
from django.contrib.auth.models import Group
from guardian.shortcuts import assign_perm
from app.models import Preset
from nodeodm.models import ProcessingNode

node, _ = ProcessingNode.objects.update_or_create(label="ODM-o", defaults={"hostname": "node", "port": 3000})
for group in Group.objects.filter(name="Default"):
    assign_perm("view_processingnode", group, node)
if not node.update_node_info():
    raise SystemExit("The ODM-o node does not answer yet")

# The options used in the ODM-o speed tests, for photos with RTK positions
options = {
    "sfm-algorithm": "triangulation", "gps-accuracy": "0.05",
    "feature-type": "sift", "feature-quality": "high", "min-num-features": "13000",
    "matcher-type": "flann", "matcher-neighbors": "8", "pc-quality": "medium",
    "orthophoto-resolution": "1.12", "skip-3dmodel": True,
}
Preset.objects.get_or_create(name="ODM-o fast map (RTK)", system=True,
                             defaults={"options": [{"name": k, "value": v} for k, v in options.items()]})
print("ODM-o node:", node, "version", node.engine_version, "-", len(node.available_options), "options")
