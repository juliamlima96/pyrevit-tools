# -*- coding: utf-8 -*-
"""
Assign Worksets

Lists every category of the model (with its number of elements and the
worksets they are on now) and every user workset, and lets the user state
"category X goes to workset Y". Run moves all the elements of those
categories, in the whole model, to the chosen worksets.

The category -> workset table is saved in mapping.yaml, next to this script,
and loaded again on the next run. A saved workset that does not exist in the
model is reported and skipped: the tool never creates worksets.

To share the table, "Export settings..." writes it to a .json file (e.g. in a
shared folder) and "Import settings..." reads such a file: its table replaces
the one on screen and becomes the saved mapping.yaml of whoever imports it.

The file stays linked (per user, in the pyRevit config): each time the tool
opens, it checks whether the linked file changed since it was last read
(fingerprint of its contents) and, if so, loads it again. Exporting links the
file too. "Unlink" stops following it.

Walls are split by type: types whose name has "WLF" are listed as
"Finishes", all other walls as "Walls". Curtain walls / curtain systems
(grids, panels, mullions) are listed under "Walls" too. Views, legend
components, elevations, HVAC zones, spaces, DWGs, project information, RVT
links, schedules, site, spot coordinates / elevations / slopes are not listed.

Only elements whose workset can be changed are listed. View-specific
elements, group members and project standards have a fixed workset (their
Workset parameter is read-only) and are left out.
"""

import io
import os
import sys
import json
import hashlib
import datetime
import clr
clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')
clr.AddReference('PresentationCore')
clr.AddReference('PresentationFramework')
clr.AddReference('WindowsBase')
clr.AddReference('System.Xaml')
clr.AddReference('System.Data')

from Autodesk.Revit.DB import *
from System.Collections.Generic import List
from System.Windows import MessageBox
from System.Windows.Markup import XamlReader
from System.IO import FileStream, FileMode, FileAccess
from System.Data import DataTable
from Microsoft.Win32 import OpenFileDialog, SaveFileDialog

from pyrevit import script
from pyrevit.coreutils import yaml

doc = __revit__.ActiveUIDocument.Document

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
MAPPING_PATH = os.path.join(SCRIPT_DIR, 'mapping.yaml')

TOOL_TITLE = "Assign Worksets"
NO_CHANGE = "(no change)"

# Shared settings file (Export / Import).
SETTINGS_FORMAT = 1
SETTINGS_FILTER = "Assign Worksets settings (*.json)|*.json"
SETTINGS_DEFAULT_NAME = "AssignWorksets_settings.json"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def load_xaml(filename):
    path = os.path.join(SCRIPT_DIR, filename)
    fs = FileStream(path, FileMode.Open, FileAccess.Read)
    try:
        return XamlReader.Load(fs)
    finally:
        fs.Close()


def load_mapping():
    """Saved table: category name -> workset name."""
    if not os.path.exists(MAPPING_PATH):
        return {}
    try:
        data = yaml.load_as_dict(MAPPING_PATH) or {}
    except Exception:
        return {}
    return dict((str(k), str(v)) for k, v in data.items() if v)


def save_mapping(mapping):
    try:
        yaml.dump_dict(mapping, MAPPING_PATH)
    except Exception as ex:
        print("WARNING: mapping.yaml not saved ({0})".format(ex))


def export_settings(path, mapping):
    """Writes the category -> workset table to a shared .json file.
    Returns the fingerprint of the file written."""
    data = {
        "tool": TOOL_TITLE,
        "format": SETTINGS_FORMAT,
        "exported_by": doc.Application.Username,
        "exported_on": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "exported_from_model": doc.Title,
        "mapping": mapping,
    }
    text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False)
    raw = text.encode("utf-8")
    with io.open(path, "wb") as f:
        f.write(raw)
    return hashlib.md5(raw).hexdigest()


def import_settings(path):
    """Reads a shared .json file. Returns (mapping, info dict, fingerprint).
    Raises ValueError when the file is not an Assign Worksets settings file."""
    with io.open(path, "rb") as f:
        raw = f.read()
    # utf-8-sig: a file saved again by Notepad may start with a BOM.
    data = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("mapping"), dict):
        raise ValueError("this is not an Assign Worksets settings file "
                         "(no \"mapping\" table in it).")
    mapping = dict((str(k), str(v)) for k, v in data["mapping"].items() if v)
    return mapping, data, hashlib.md5(raw).hexdigest()


def exported_text(data):
    """'julia, 2026-11-24 16:07': who exported a settings file, and when."""
    return "{0}, {1}".format(data.get("exported_by") or "?",
                             data.get("exported_on") or "?")


# -- per-user options (pyRevit config of this user, not shared) -------------

def get_option(name):
    try:
        return script.get_config().get_option(name, "") or ""
    except Exception:
        return ""


def set_options(**values):
    try:
        cfg = script.get_config()
        for name, value in values.items():
            setattr(cfg, name, value)
        script.save_config()
    except Exception as ex:
        print("WARNING: pyRevit settings not saved ({0})".format(ex))


def get_last_folder():
    return get_option("last_settings_folder")


def set_last_folder(path):
    set_options(last_settings_folder=os.path.dirname(path))


def get_link():
    """The settings file this user follows: (path, fingerprint when last
    read). ('', '') when there is none."""
    return get_option("linked_settings_file"), get_option("linked_settings_hash")


def set_link(path, fingerprint):
    set_options(linked_settings_file=path, linked_settings_hash=fingerprint)


def sync_linked_settings(saved):
    """When the user follows a settings file and it changed since it was last
    read, it replaces the saved settings. Returns (settings, info line)."""
    path, fingerprint = get_link()
    if not path:
        if saved:
            return saved, "mapping.yaml (last used on this computer)"
        return saved, "none saved yet"

    name = os.path.basename(path)
    if not os.path.isfile(path):
        return saved, ("linked to {0} - FILE NOT FOUND, the last saved settings "
                       "are used".format(path))
    try:
        mapping, data, new_fingerprint = import_settings(path)
    except Exception as ex:
        return saved, ("linked to {0} - FILE NOT READ ({1}), the last saved "
                       "settings are used".format(path, ex))

    if new_fingerprint != fingerprint:
        save_mapping(mapping)
        set_link(path, new_fingerprint)
        return mapping, "UPDATED from the linked {0} ({1})".format(
            name, exported_text(data))
    if mapping != saved:
        return saved, ("linked to {0} - YOUR SETTINGS DIFFER from it (Import "
                       "to take the file's, Export to publish yours)".format(name))
    return saved, "linked to {0} (up to date, {1})".format(name, exported_text(data))


# ---------------------------------------------------------------------------
# Model data
# ---------------------------------------------------------------------------

def collect_worksets():
    """User worksets: name -> workset id (int)."""
    return dict((ws.Name, ws.Id.IntegerValue)
                for ws in FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset))

TARGET_CATEGORIES = [
    BuiltInCategory.OST_PlumbingFixtures,
    BuiltInCategory.OST_PlumbingEquipment,
    BuiltInCategory.OST_MechanicalEquipment,
    BuiltInCategory.OST_Ceilings,
    BuiltInCategory.OST_SpecialityEquipment,
    BuiltInCategory.OST_Doors,
    BuiltInCategory.OST_Windows,
    BuiltInCategory.OST_ElectricalFixtures,
    BuiltInCategory.OST_Floors,
    BuiltInCategory.OST_Stairs,
    BuiltInCategory.OST_Ramps,
    BuiltInCategory.OST_StairsRailing,
    BuiltInCategory.OST_Furniture,
    BuiltInCategory.OST_LightingFixtures,
    BuiltInCategory.OST_Casework,
    BuiltInCategory.OST_Levels,
    BuiltInCategory.OST_Grids,
    BuiltInCategory.OST_Rooms,
    BuiltInCategory.OST_Areas,
    BuiltInCategory.OST_ShaftOpening,
    BuiltInCategory.OST_RoomSeparationLines,
    BuiltInCategory.OST_CLines,
    BuiltInCategory.OST_IOSModelGroups,

    # Classificacao de paredes do segundo script
    BuiltInCategory.OST_Walls,
    BuiltInCategory.OST_CurtainWallPanels,
    BuiltInCategory.OST_CurtainWallMullions,
    BuiltInCategory.OST_CurtaSystem,
    BuiltInCategory.OST_CurtainGrids,
    BuiltInCategory.OST_CurtainGridsSystem,
    BuiltInCategory.OST_CurtainGridsWall,
    BuiltInCategory.OST_CurtainGridsRoof,
    BuiltInCategory.OST_CurtainGridsCurtaSystem
]




def id_value(element_id):
    """Integer value of an ElementId (IntegerValue was removed in Revit 2026)."""
    value = getattr(element_id, "Value", None)
    if value is None:
        value = element_id.IntegerValue
    return int(value)


def builtin_ids(names):
    """Ids of the given BuiltInCategory members (those this Revit version has)."""
    ids = set()
    for name in names:
        bic = getattr(BuiltInCategory, name, None)
        if bic is not None:
            ids.add(int(bic))
    return ids


# Walls and everything curtain wall / curtain system go to the "Walls" line,
# except walls whose type name has "WLF": those go to "Finishes".
WALLS = "Walls - Partitions"
FINISHES = "Walls - Finishes"
FINISH_TAG = "WLF"
WALL_ID = int(BuiltInCategory.OST_Walls)
CURTAIN_IDS = builtin_ids([
    "OST_CurtaSystem", "OST_CurtainGrids", "OST_CurtainGridsSystem",
    "OST_CurtainGridsWall", "OST_CurtainGridsRoof", "OST_CurtainGridsCurtaSystem",
    "OST_CurtainWallPanels", "OST_CurtainWallMullions",
])


def type_name(el):
    el_type = doc.GetElement(el.GetTypeId())
    if el_type is None:
        return ""
    p = el_type.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM)
    if p is not None and p.AsString():
        return p.AsString()
    try:
        return Element.Name.GetValue(el_type) or ""
    except Exception:
        return ""


def list_name(el, category):
    """Name of the line the element is listed under, or None when its
    category is left out of the list."""
    cat_id = id_value(category.Id)

    #Walls
    if cat_id == WALL_ID:
        if FINISH_TAG in type_name(el).upper():
            return FINISHES
        return WALLS

    #Curtain Walls
    if cat_id in CURTAIN_IDS:
        return WALLS
    
    return category.Name


def collect_elements():
    """Elements whose workset can be changed, by list name (category name,
    or Walls / Finishes, see list_name):
    {name: [(element id, current workset id)]}."""
    by_category = {}
    for cat in TARGET_CATEGORIES:

        elements = FilteredElementCollector(doc).OfCategory(cat).WhereElementIsNotElementType()

        for el in elements:
            if not el.IsValidObject:
                continue
            if el.Category is None:
                continue
            if id_value(el.Category.Id) != int(cat):
                continue

            param = el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)
            if param is None or param.IsReadOnly:
                continue

            name = list_name(el, el.Category)

            by_category.setdefault(name, []).append((el.Id, param.AsInteger()))

    return by_category



def current_text(items, workset_names):
    """'WS_A (120), WS_B (3)': worksets of the elements of a category."""
    counts = {}
    for _, workset_id in items:
        name = workset_names.get(workset_id, "?")
        counts[name] = counts.get(name, 0) + 1
    ordered = sorted(counts.items(), key=lambda c: (-c[1], c[0]))
    return ", ".join("{0} ({1})".format(name, n) for name, n in ordered)


# ---------------------------------------------------------------------------
# Window
# ---------------------------------------------------------------------------

class AssignWindow(object):

    def __init__(self, elements, worksets, saved):
        """saved: category -> workset table to start from."""
        self.elements = elements
        self.worksets = worksets
        self.saved = saved
        self.confirmed = False
        self.assignments = {}   # category -> workset name

        self.window = load_xaml("ui_select.xaml")
        find = self.window.FindName
        self.header = find("CategoriesHeader")
        self.grid = find("CategoriesGrid")
        self.search_box = find("SearchBox")
        self.bulk_combo = find("BulkCombo")
        self.unlink_button = find("UnlinkButton")
        self.missing = []

        names = sorted(worksets, key=lambda n: n.lower())
        choices = List[str]([NO_CHANGE] + names)
        self.grid.Columns[3].ItemsSource = choices
        self.bulk_combo.ItemsSource = choices
        self.bulk_combo.SelectedIndex = 0

        workset_names = dict((i, n) for n, i in worksets.items())
        self.table = DataTable("Categories")
        self.table.Columns.Add("Category", clr.GetClrType(str))
        self.table.Columns.Add("Count", clr.GetClrType(int))
        self.table.Columns.Add("Current", clr.GetClrType(str))
        self.table.Columns.Add("Target", clr.GetClrType(str))

        for category in sorted(elements, key=lambda n: n.lower()):
            row = self.table.NewRow()
            row["Category"] = category
            row["Count"] = len(elements[category])
            row["Current"] = current_text(elements[category], workset_names)
            row["Target"] = NO_CHANGE
            self.table.Rows.Add(row)
        self.grid.ItemsSource = self.table.DefaultView

        self.apply_mapping(saved)
        self.update_unlink_button()
        self.update_header()

        self.search_box.TextChanged += self.on_search
        find("BulkButton").Click += self.on_bulk
        find("ImportButton").Click += self.on_import
        find("ExportButton").Click += self.on_export
        self.unlink_button.Click += self.on_unlink
        find("RunButton").Click += self.on_run
        find("CancelButton").Click += self.on_cancel

    def apply_mapping(self, mapping):
        """Fills the 'goes to' column from a category -> workset table.
        Categories not in it go to (no change). Keeps in self.missing the
        entries whose workset is missing in this model: [(category, workset)]."""
        self.missing = []
        for row in self.table.Rows:
            category = row["Category"]
            target = mapping.get(category)
            if target and target not in self.worksets:
                self.missing.append((category, target))
                target = None
            row["Target"] = target or NO_CHANGE

    def update_unlink_button(self):
        linked = get_link()[0]
        self.unlink_button.IsEnabled = bool(linked)
        self.unlink_button.ToolTip = (
            "Stops following {0}: the tool no longer updates your settings "
            "from it.".format(linked) if linked else "No settings file linked.")

    def update_header(self):
        shown = self.table.DefaultView.Count
        text = "Categories: {0}".format(self.table.Rows.Count)
        if shown != self.table.Rows.Count:
            text += " ({0} shown)".format(shown)
        self.header.Text = text

    def read_assignments(self):
        """Category -> workset name, as on screen now."""
        # An open cell edit is written to the table before it is read.
        self.grid.CommitEdit()
        self.grid.CommitEdit()
        assignments = {}
        for row in self.table.Rows:
            target = row["Target"]
            if target and target != NO_CHANGE:
                assignments[row["Category"]] = target
        return assignments

    # -- events -----------------------------------------------------------

    def on_search(self, sender, args):
        """Shows only the categories whose name or current worksets contain
        the text. Hidden rows stay in the table and keep their workset."""
        text = (self.search_box.Text or "").strip()
        # Characters with a meaning inside a RowFilter LIKE pattern.
        for ch in ("[", "]", "*", "%"):
            text = text.replace(ch, "\x00" + ch + "\x01")
        text = text.replace("\x00", "[").replace("\x01", "]").replace("'", "''")
        if text:
            self.table.DefaultView.RowFilter = " OR ".join(
                "{0} LIKE '%{1}%'".format(col, text)
                for col in ("Category", "Current"))
        else:
            self.table.DefaultView.RowFilter = ""
        self.update_header()

    def on_bulk(self, sender, args):
        target = self.bulk_combo.SelectedItem
        if target is None:
            return
        rows = list(self.grid.SelectedItems)
        if not rows:
            MessageBox.Show("Select one or more categories in the list first.",
                            TOOL_TITLE)
            return
        for row_view in rows:
            row_view["Target"] = target

    def on_export(self, sender, args):
        """Writes the table on screen to a .json file other people import."""
        mapping = self.mapping_for(self.read_assignments())
        if not mapping:
            MessageBox.Show("No category has a workset to go to: nothing to "
                            "export.", TOOL_TITLE)
            return

        dialog = SaveFileDialog()
        dialog.Title = "Export Assign Worksets settings"
        dialog.Filter = SETTINGS_FILTER
        dialog.FileName = SETTINGS_DEFAULT_NAME
        folder = get_last_folder()
        if folder and os.path.isdir(folder):
            dialog.InitialDirectory = folder
        if not dialog.ShowDialog(self.window):
            return
        path = dialog.FileName

        try:
            fingerprint = export_settings(path, mapping)
        except Exception as ex:
            MessageBox.Show("The settings were not exported:\n{0}".format(ex),
                            TOOL_TITLE)
            return
        set_last_folder(path)
        # Whoever exports follows the file too, like whoever imports it.
        set_link(path, fingerprint)
        self.saved = mapping
        save_mapping(mapping)
        self.update_unlink_button()
        MessageBox.Show(
            "{0} categor(y/ies) exported to:\n{1}\n\n"
            "Other people load this file once with \"Import settings...\". "
            "From then on the tool updates them by itself whenever the file "
            "is exported again.".format(len(mapping), path), TOOL_TITLE)

    def on_import(self, sender, args):
        """Loads a .json file: its table replaces the one on screen and
        becomes the saved mapping.yaml."""
        dialog = OpenFileDialog()
        dialog.Title = "Import Assign Worksets settings"
        dialog.Filter = SETTINGS_FILTER
        folder = get_last_folder()
        if folder and os.path.isdir(folder):
            dialog.InitialDirectory = folder
        if not dialog.ShowDialog(self.window):
            return
        path = dialog.FileName

        try:
            mapping, data, fingerprint = import_settings(path)
        except Exception as ex:
            MessageBox.Show("The settings were not imported:\n{0}".format(ex),
                            TOOL_TITLE)
            return
        set_last_folder(path)
        # From now on, a new export of this file updates this user by itself.
        set_link(path, fingerprint)

        # An open cell edit is closed first, so it does not overwrite the
        # imported value afterwards.
        self.grid.CommitEdit()
        self.grid.CommitEdit()
        self.saved = mapping
        save_mapping(mapping)
        self.apply_mapping(mapping)
        self.update_unlink_button()

        missing = len(self.missing)
        not_in_model = len([c for c in mapping if c not in self.elements])
        MessageBox.Show(
            "{0} categor(y/ies) in the file:\n"
            "  {1} set in this model\n"
            "  {2} skipped (workset not found in this model)\n"
            "  {3} not in this model (kept for other models)\n\n"
            "These are now your saved settings. Check the list and press Run "
            "to move the elements.\n\n"
            "This file stays linked: when someone exports it again, the tool "
            "loads the new version the next time you open it.".format(
                len(mapping), len(mapping) - missing - not_in_model,
                missing, not_in_model),
            TOOL_TITLE)

    def on_unlink(self, sender, args):
        path = get_link()[0]
        if not path:
            return
        set_link("", "")
        self.update_unlink_button()
        MessageBox.Show(
            "The tool no longer follows:\n{0}\n\nYour current settings are "
            "kept.".format(path), TOOL_TITLE)

    def on_cancel(self, sender, args):
        self.confirmed = False
        self.window.Close()

    def on_run(self, sender, args):
        self.assignments = self.read_assignments()
        if not self.assignments:
            MessageBox.Show("No category has a workset to go to.", TOOL_TITLE)
            return
        self.confirmed = True
        self.window.Close()

    # -- result -----------------------------------------------------------

    def mapping_for(self, assignments):
        """Saved table updated with the given assignments. A saved entry
        whose workset is missing in this model, or whose category is not in
        this model, is kept, unless the category got a new workset."""
        mapping = dict(self.saved)
        for category in self.elements:
            if category in assignments:
                mapping[category] = assignments[category]
            elif mapping.get(category) in self.worksets:
                del mapping[category]
        return mapping

    def mapping_to_save(self):
        return self.mapping_for(self.assignments)


# ---------------------------------------------------------------------------
# Run
# ---------------------------------------------------------------------------

def prepare_elements(elements, worksets, assignments):

    elements_to_change = []
    results = []

    for category in sorted(assignments, key=lambda n: n.lower()):
        target_id = worksets[assignments[category]]
        res = {
            'category': category,
            'workset': assignments[category],
            'changed': 0,
            'already': 0,
            'skipped_owned': 0,
            'skipped_readonly': 0,
            'skipped_invalid': 0,
            'failed': 0
        }
        results.append(res)

        for element_id, current_ws_id in elements[category]:
            # Ignora elementos que ja estao corretos
            if current_ws_id == target_id:
                res['already'] += 1
                continue

            # Recupera apenas os elementos que precisam mudar
            el = doc.GetElement(element_id)
            if el is None or not el.IsValidObject:
                res['skipped_invalid'] += 1
                continue

            # Confirma o workset atual
            if el.WorksetId.IntegerValue == target_id:
                res['already'] += 1
                continue

            # Verifica ownership
            status = WorksharingUtils.GetCheckoutStatus(
                doc, el.Id
            )

            if status == CheckoutStatus.OwnedByOtherUser:
                res['skipped_owned'] += 1
                continue

            # Verifica o parametro
            param = el.get_Parameter(
                BuiltInParameter.ELEM_PARTITION_PARAM
            )

            if param is None or param.IsReadOnly:
                res['skipped_readonly'] += 1
                continue

            # Guarda os elementos que precisam mudar
            elements_to_change.append(
                (element_id, target_id, res)
            )

    return elements_to_change, results

def assign(elements_to_change):

    if not elements_to_change:
        return

    t = Transaction(doc, TOOL_TITLE)
    try:
        if t.Start() != TransactionStatus.Started:
            raise Exception("Transaction could not be started.")

        for element_id, target_id, res in elements_to_change:
            el = doc.GetElement(element_id)

            if el is None or not el.IsValidObject:
                res['skipped_invalid'] += 1
                continue

            param = el.get_Parameter(BuiltInParameter.ELEM_PARTITION_PARAM)

            if param is None or param.IsReadOnly:
                res['skipped_readonly'] += 1
                continue

            if param.AsInteger() == target_id:
                res['already'] += 1
                continue

            if param.Set(target_id):
                res['changed'] += 1
            else:
                res['failed'] += 1

        commit_status = t.Commit()

        if commit_status != TransactionStatus.Committed:
            raise Exception(
                "Transaction was not committed: {}".format(
                    commit_status
                )
            )

    except Exception:
        if t.GetStatus() == TransactionStatus.Started:
            t.RollBack()
        raise

def print_report(results):

    print("Assign Worksets - {}".format(doc.Title))
    print("=" * 60)

    for res in results:

        print("{} -> {}".format(
            res['category'],
            res['workset']
        ))

        print("    Moved: {}".format(res['changed']))
        print("    Already there: {}".format(res['already']))
        print("    Owned by others: {}".format(res['skipped_owned']))
        print("    Read-only: {}".format(res['skipped_readonly']))
        print("    Invalid: {}".format(res['skipped_invalid']))
        print("    Failed: {}".format(res['failed']))

        print("-" * 60)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if doc.IsFamilyDocument:
    MessageBox.Show("This tool only runs in project documents.", TOOL_TITLE)
    sys.exit()

if not doc.IsWorkshared:
    MessageBox.Show("The active model is not workshared: it has no worksets.",
                    TOOL_TITLE)
    sys.exit()

worksets = collect_worksets()
elements = collect_elements()

saved, _ = sync_linked_settings(load_mapping())
assign_window = AssignWindow(elements, worksets, saved)
assign_window.window.ShowDialog()

if not assign_window.confirmed:
    sys.exit()

save_mapping(assign_window.mapping_to_save())
try:

    elements_to_change, results = prepare_elements(
        elements,
        worksets,
        assign_window.assignments
    )
    assign(elements_to_change)

except Exception as ex:
    MessageBox.Show(
        "An error occurred:\n{}".format(ex),
        TOOL_TITLE
    )
    sys.exit()

print_report(results)

# Total de elementos por resultado
total_changed = sum(r['changed'] for r in results)
total_already = sum(r['already'] for r in results)
total_owned = sum(r['skipped_owned'] for r in results)
total_invalid = sum(r['skipped_invalid'] for r in results)
total_readonly = sum(r['skipped_readonly'] for r in results)
total_failed = sum(r['failed'] for r in results)

msg = (
    "{} element(s) moved.\n"
    "{} already on the right workset.\n"
).format(total_changed, total_already)

if total_owned:
    msg += "\n{} skipped - owned by other users.".format(
        total_owned
    )

if total_invalid:
    msg += "\n{} skipped - invalid elements.".format(
        total_invalid
    )

if total_readonly:
    msg += "\n{} skipped - read-only or missing parameter.".format(
        total_readonly
    )

if total_failed:
    msg += "\n{} failed to change workset.".format(
        total_failed
    )

msg += "\n\nDetails are in the pyRevit output window."

MessageBox.Show(msg, TOOL_TITLE)