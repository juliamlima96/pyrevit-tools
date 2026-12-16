 # -*- coding: utf-8 -*-

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
#.NET Imports
import clr
clr.AddReference('System')
clr.AddReference("System.Core")

from Autodesk.Revit.DB import *
from pyrevit import forms, script

# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app    = __revit__.Application
uidoc  = __revit__.ActiveUIDocument
doc    = __revit__.ActiveUIDocument.Document #type:Document
output = script.get_output()

# ╔═╗╦ ╦╔╗╔╔═╗╔╦╗╦╔═╗╔╗╔╔═╗
# ╠╣ ║ ║║║║║   ║ ║║ ║║║║╚═╗
# ╚  ╚═╝╝╚╝╚═╝ ╩ ╩╚═╝╝╚╝╚═╝
#==================================================
def get_template_guids(sp_file_path):
    """Reads the shared parameters file through the Revit API and returns
    a set of GUIDs (lowercase str). Restores the shared parameters file
    originally set in Revit at the end."""
    original_path = app.SharedParametersFilename
    guids = set()
    try:
        app.SharedParametersFilename = sp_file_path
        def_file = app.OpenSharedParameterFile()
        if not def_file:
            return None
        for group in def_file.Groups:
            for definition in group.Definitions:
                guids.add(str(definition.GUID).lower())
    finally:
        # Restore the original path so the user's settings are left untouched
        app.SharedParametersFilename = original_path or ""
    return guids


def get_param_type(shared_param):
    """Returns a readable data type for the parameter (Text, Yes/No,
    Integer, Length, ...). Works on Revit 2022+ (ForgeTypeId) and older
    versions (ParameterType)."""
    definition = shared_param.GetDefinition()
    try:
        # Revit 2022+
        type_id = definition.GetDataType()
        if not type_id or not type_id.TypeId:
            return "Unknown"
        if Category.IsBuiltInCategory(type_id):
            # Family Type parameter: the data type is a category
            bic = Category.GetBuiltInCategory(type_id)
            return "Family Type: {}".format(LabelUtils.GetLabelFor(bic))
        return LabelUtils.GetLabelForSpec(type_id)
    except AttributeError:
        # Older Revit (ParameterType API)
        try:
            return LabelUtils.GetLabelFor(definition.ParameterType)
        except Exception:
            return str(definition.ParameterType)
    except Exception:
        return "Unknown"


def guid_key(guid):
    return str(guid).lower()


def get_bound_params():
    """Shared parameters bound to categories as project parameters.
    Returns {guid: "Instance" or "Type"}."""
    bound = {}
    it = doc.ParameterBindings.ForwardIterator()
    while it.MoveNext():
        definition = it.Key
        if isinstance(definition, InternalDefinition):
            elem = doc.GetElement(definition.Id)
            if isinstance(elem, SharedParameterElement):
                kind = "Instance" if isinstance(it.Current, InstanceBinding) else "Type"
                bound[guid_key(elem.GuidValue)] = kind
    return bound


def find_param_origins(guids_to_find):
    """Finds which loaded families have each shared parameter, WITHOUT
    opening the families:
      - type params: checked on every family type (placed or not)
      - instance params: checked on one placed instance per family
    Returns ({guid: set(family names)}, {guid: set("Instance"/"Type")})."""
    origins = {g: set() for g in guids_to_find}
    kinds = {g: set() for g in guids_to_find}
    if not guids_to_find:
        return origins, kinds

    def collect(element, family_name, kind):
        for prm in element.Parameters:
            if prm.IsShared:
                g = guid_key(prm.GUID)
                if g in origins:
                    origins[g].add(family_name)
                    kinds[g].add(kind)

    # Type parameters (all loadable family types)
    type_to_family = {}
    for sym in FilteredElementCollector(doc).OfClass(FamilySymbol):
        type_to_family[str(sym.Id)] = sym.FamilyName
        collect(sym, sym.FamilyName, "Type")

    # Instance parameters (one placed instance per family is enough)
    seen_families = set()
    for inst in FilteredElementCollector(doc).OfClass(FamilyInstance).WhereElementIsNotElementType():
        family_name = type_to_family.get(str(inst.GetTypeId()))
        if not family_name or family_name in seen_families:
            continue
        seen_families.add(family_name)
        collect(inst, family_name, "Instance")

    return origins, kinds


def param_kind(guid):
    """Instance, Type, Instance/Type (differs between families) or Unknown."""
    if guid in bound_params:
        return bound_params[guid]
    found = param_kinds.get(guid)
    if not found:
        return "Unknown"
    return "/".join(sorted(found))


def origin_label(guid):
    if guid in bound_params:
        return "Project Parameter"
    fams = sorted(param_origins.get(guid, []))
    if not fams:
        return "Family: not found (unused, or instance param of unplaced family)"
    if len(fams) > 3:
        return "Family: " + ", ".join(fams[:3]) + " +{} more".format(len(fams) - 3)
    return "Family: " + ", ".join(fams)


def origin_sort_key(guid):
    """Project Parameter first, then families (by name), then not found."""
    if guid in bound_params:
        group = 0
    elif param_origins.get(guid):
        group = 1
    else:
        group = 2
    return (group, origin_label(guid).lower())


class SharedParamItem(forms.TemplateListItem):
    """List item: Instance/Type | data type | "Name" | origin | ID."""
    @property
    def name(self):
        guid = guid_key(self.item.GuidValue)
        return '{}  |  {}  |  "{}"  |  {}  |  ID: {}'.format(
            param_kind(guid),
            param_types.get(guid, "Unknown"),
            self.item.Name,
            origin_label(guid),
            self.item.GuidValue
        )


# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================

# 1. All shared parameters in the model
shared_params = (
    FilteredElementCollector(doc)
    .OfClass(SharedParameterElement)
    .ToElements()
)

if not shared_params:
    forms.alert("No shared parameters found in the model.", exitscript=True)

# 2. Pick the shared parameters template file
sp_file = forms.pick_file(
    file_ext='txt',
    title='Select the Shared Parameters template file'
)
if not sp_file:
    script.exit()

template_guids = get_template_guids(sp_file)
if template_guids is None:
    forms.alert("Could not open the file:\n{}".format(sp_file), exitscript=True)

# 3. Compare GUIDs -> model parameters that are NOT in the template
not_in_template = [
    p for p in shared_params
    if str(p.GuidValue).lower() not in template_guids
]

if not not_in_template:
    forms.alert("All shared parameters in the model are in the template.", exitscript=True)

# Data type of each parameter (computed once, keyed by GUID)
param_types = {guid_key(p.GuidValue): get_param_type(p) for p in not_in_template}

# Origin of each parameter: project parameter, or which families have it
bound_params = get_bound_params()
param_origins, param_kinds = find_param_origins(set(
    guid_key(p.GuidValue) for p in not_in_template
    if guid_key(p.GuidValue) not in bound_params
))

# Sort: Instance/Type -> data type -> origin -> name
not_in_template.sort(key=lambda p: (
    param_kind(guid_key(p.GuidValue)).lower(),
    param_types.get(guid_key(p.GuidValue), "Unknown").lower(),
    origin_sort_key(guid_key(p.GuidValue)),
    p.Name.lower()
))

# 4. Multiselect
selected = forms.SelectFromList.show(
    [SharedParamItem(p) for p in not_in_template],
    title='Shared Parameters not in template ({})'.format(len(not_in_template)),
    button_name='Delete selected',
    multiselect=True,
    width=1100
)
if not selected:
    script.exit()

if not forms.alert(
    "Delete {} shared parameter(s) from the model?\n"
    "Any values filled in these parameters will be lost.".format(len(selected)),
    yes=True, no=True
):
    script.exit()

# 5. Transaction deleting the selected parameters
deleted, failed = [], []
t = Transaction(doc, 'Delete Shared Parameters not in template')
t.Start()
try:
    for p in selected:
        name, guid = p.Name, p.GuidValue
        try:
            doc.Delete(p.Id)
            deleted.append((name, guid))
        except Exception as e:
            failed.append((name, guid, str(e)))
    t.Commit()
except Exception as e:
    t.RollBack()
    forms.alert("Error, nothing was deleted:\n{}".format(e), exitscript=True)

# Report
output.print_md("## Shared Parameters deleted: {}".format(len(deleted)))
for name, guid in deleted:
    print("{}  [{}]".format(name, guid))

if failed:
    output.print_md("## Failed: {}".format(len(failed)))
    for name, guid, err in failed:
        print("{}  [{}]  -> {}".format(name, guid, err))
