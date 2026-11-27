# -*- coding: utf-8 -*-
__title__ = "Worksets Creation"
__doc__ = """Batch-create worksets.
- Lists existing worksets (with editable Visible in all views)
- Creates new worksets from a list (one per line)
- Deletes worksets (right-click)
- Exports / imports the workset list as JSON"""

# ╦╔╦╗╔═╗╔═╗╦═╗╔╦╗╔═╗
# ║║║║╠═╝║ ║╠╦╝ ║ ╚═╗
# ╩╩ ╩╩  ╚═╝╩╚═ ╩ ╚═╝
#==================================================
import io
import json

from Autodesk.Revit.DB import (FilteredWorksetCollector, WorksetKind, Workset,
                               WorksetTable, WorksetDefaultVisibilitySettings,
                               Transaction, Document, FilteredElementCollector,
                               ElementWorksetFilter)
from pyrevit import forms, script
from pyrevit.forms import Reactive, reactive

# Exclusão de worksets só existe na API a partir do Revit 2022
try:
    from Autodesk.Revit.DB import DeleteWorksetSettings, DeleteWorksetOption
    CAN_DELETE_API = True
except ImportError:
    CAN_DELETE_API = False

#.NET Imports
import clr
clr.AddReference('System')
clr.AddReference('PresentationFramework')
from System.Collections.ObjectModel import ObservableCollection
from System.Windows.Controls import ContextMenu, MenuItem

try:
    unicode
except NameError:          # CPython 3 engine
    unicode = str


# ╦  ╦╔═╗╦═╗╦╔═╗╔╗ ╦  ╔═╗╔═╗
# ╚╗╔╝╠═╣╠╦╝║╠═╣╠╩╗║  ║╣ ╚═╗
#  ╚╝ ╩ ╩╩╚═╩╩ ╩╚═╝╩═╝╚═╝╚═╝
#==================================================
app    = __revit__.Application
uidoc  = __revit__.ActiveUIDocument
doc    = __revit__.ActiveUIDocument.Document #type:Document

XAML_FILE = script.get_bundle_file('ui.xaml')

TRUE_WORDS  = ('true', '1', 'sim', 'yes', 'visivel', u'visível')
FALSE_WORDS = ('false', '0', 'nao', u'não', 'no', 'oculto', 'hidden')


# ╔═╗╦ ╦╔╗╔╔═╗╔╦╗╦╔═╗╔╗╔╔═╗
# ╠╣ ║ ║║║║║   ║ ║║ ║║║║╚═╗
# ╚  ╚═╝╝╚╝╚═╝ ╩ ╩╚═╝╝╚╝╚═╝
#==================================================
def get_user_worksets():
    """Worksets de usuário do modelo, ordenados por nome."""
    worksets = FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset).ToWorksets()
    return sorted(worksets, key=lambda w: w.Name.lower())


def get_visibility_settings():
    return WorksetDefaultVisibilitySettings.GetWorksetDefaultVisibilitySettings(doc)


def parse_bool(text):
    """Converte texto em bool. Retorna None se não reconhecer."""
    t = text.strip().lower()
    if t in TRUE_WORDS:
        return True
    if t in FALSE_WORDS:
        return False
    return None


def parse_lines(text, default_visible):
    """Lê o TextBox -> (lista de (nome, visible), lista de erros).
    Formato de cada linha: 'Nome'  ou  'Nome; true/false'."""
    items, errors, seen = [], [], set()
    for raw in text.replace('\r', '').split('\n'):
        line = raw.strip()
        if not line:
            continue

        name, visible = line, default_visible
        if ';' in line:
            name, flag = line.rsplit(';', 1)
            name = name.strip()
            visible = parse_bool(flag)
            if visible is None:
                errors.append(u"'{}': invalid visibility value ('{}')".format(line, flag.strip()))
                continue

        if not name:
            continue
        key = name.lower()
        if key in seen:          # duplicado na própria lista
            continue
        seen.add(key)
        items.append((name, visible))
    return items, errors


def count_elements_in_workset(workset_id):
    return FilteredElementCollector(doc).WherePasses(
        ElementWorksetFilter(workset_id, False)).GetElementCount()


def read_json_worksets(path):
    """Aceita {"worksets": [...]} ou uma lista pura.
    Cada item pode ser "Nome" ou {"name": "...", "visible_in_all_views": bool}."""
    with io.open(path, 'r', encoding='utf-8-sig') as f:
        data = json.load(f)

    if isinstance(data, dict):
        data = data.get('worksets', [])
    if not isinstance(data, list):
        raise ValueError(u"Unrecognized JSON format.")

    result = []
    for item in data:
        if isinstance(item, dict):
            name = item.get('name')
            visible = item.get('visible_in_all_views', True)
        else:
            name, visible = item, True
        if name and unicode(name).strip():
            result.append((unicode(name).strip(), bool(visible)))
    return result


# ╔═╗╦  ╔═╗╔═╗╔═╗╔═╗╔═╗
# ║  ║  ╠═╣╚═╗╚═╗║╣ ╚═╗
# ╚═╝╩═╝╩ ╩╚═╝╚═╝╚═╝╚═╝
#==================================================
class WorksetItem(Reactive):
    """Linha do DataGrid de worksets existentes."""
    def __init__(self, workset, visible):
        self.workset_id = workset.Id
        self._name = workset.Name
        self._visible = visible
        self.original_visible = visible

    @reactive
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        self._name = value

    @reactive
    def visible(self):
        return self._visible

    @visible.setter
    def visible(self, value):
        self._visible = value

    @property
    def changed(self):
        return self._visible != self.original_visible


class WorksetsWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, XAML_FILE)
        self.items = ObservableCollection[object]()
        self.existing_grid.ItemsSource = self.items
        self.build_context_menu()
        self.load_existing()

    # ---------- helpers ----------
    def build_context_menu(self):
        menu = ContextMenu()
        item = MenuItem()
        item.Header = u"Delete selected workset(s)..."
        item.Foreground = self.FindResource("Danger")
        item.Click += self.delete_click
        menu.Items.Add(item)
        self.existing_grid.ContextMenu = menu

    def load_existing(self, keep_pending=False):
        """Recarrega a lista. Com keep_pending=True, mantém as alterações de
        visibilidade feitas no grid que ainda não foram aplicadas."""
        pending = {}
        if keep_pending:
            pending = dict((i.workset_id.IntegerValue, i.visible) for i in self.items if i.changed)

        self.items.Clear()
        settings = get_visibility_settings()
        for ws in get_user_worksets():
            item = WorksetItem(ws, settings.IsWorksetVisible(ws.Id))
            if ws.Id.IntegerValue in pending:
                item.visible = pending[ws.Id.IntegerValue]
            self.items.Add(item)
        self.existing_header.Text = u"Existing worksets ({})".format(self.items.Count)

    def set_status(self, text):
        self.status_tb.Text = text

    # ---------- eventos ----------
    def apply_click(self, sender, args):
        # Garante que a edição do checkbox no grid foi confirmada
        self.existing_grid.CommitEdit()

        default_visible = bool(self.default_visible_cb.IsChecked)
        new_items, errors = parse_lines(self.new_tb.Text or u"", default_visible)
        changed = [i for i in self.items if i.changed]

        if not new_items and not changed:
            self.set_status(u"Nothing to apply.")
            if errors:
                forms.alert(u"\n".join(errors), title="Worksets Creation")
            return

        created, skipped, failed = [], [], []
        vis_updated = 0

        t = Transaction(doc, "Create Worksets")
        t.Start()
        try:
            settings = get_visibility_settings()

            # 1) Cria os novos worksets
            for name, visible in new_items:
                if not WorksetTable.IsWorksetNameUnique(doc, name):
                    skipped.append(name)
                    continue
                try:
                    ws = Workset.Create(doc, name)
                    settings.SetWorksetVisibility(ws.Id, visible)
                    created.append(name)
                except Exception as ex:
                    failed.append(u"'{}': {}".format(name, ex))

            # 2) Atualiza Visible in all views dos existentes alterados no grid
            for item in changed:
                try:
                    settings.SetWorksetVisibility(item.workset_id, item.visible)
                    vis_updated += 1
                except Exception as ex:
                    failed.append(u"'{}' (visibility): {}".format(item.name, ex))

            t.Commit()
        except Exception as ex:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            forms.alert(u"Error while applying:\n{}".format(ex), title="Worksets Creation")
            return

        # Remove do TextBox o que foi criado/ignorado; mantém só linhas com problema
        done = set(n.lower() for n in created + skipped)
        remaining = []
        for raw in (self.new_tb.Text or u"").replace('\r', '').split('\n'):
            line = raw.strip()
            if not line:
                continue
            name = line.rsplit(';', 1)[0].strip() if ';' in line else line
            if name.lower() not in done:
                remaining.append(line)
        self.new_tb.Text = u"\n".join(remaining)

        self.load_existing()

        self.set_status(u"{} created · {} already existed · {} visibility change(s) · {} error(s)".format(
            len(created), len(skipped), vis_updated, len(failed) + len(errors)))

        report = []
        if skipped:
            report.append(u"Already existed (skipped):\n  - " + u"\n  - ".join(skipped))
        if failed or errors:
            report.append(u"Errors:\n  - " + u"\n  - ".join(failed + errors))
        if report:
            forms.alert(u"\n\n".join(report), title="Worksets Creation")

    def delete_click(self, sender, args):
        if not CAN_DELETE_API:
            forms.alert(u"Deleting worksets through the API requires Revit 2022 or later.",
                        title="Worksets Creation")
            return

        self.existing_grid.CommitEdit()
        selected = list(self.existing_grid.SelectedItems)
        if not selected:
            self.set_status(u"Select at least one workset to delete.")
            return

        selected_ids = set(i.workset_id.IntegerValue for i in selected)
        remaining = [i for i in self.items if i.workset_id.IntegerValue not in selected_ids]
        if not remaining:
            forms.alert(u"You cannot delete all worksets in the model.",
                        title="Worksets Creation")
            return

        names = [i.name for i in selected]
        names_txt = u"\n  - ".join(names)
        total = sum(count_elements_in_workset(i.workset_id) for i in selected)

        MOVE   = u"Move elements to another workset"
        DELETE = u"Delete the elements as well"

        # Decide o que fazer com os elementos
        target_id = None
        if total > 0:
            option = forms.CommandSwitchWindow.show(
                [MOVE, DELETE],
                message=u"{} element(s) in the selected worksets. What should happen to them?".format(total))
            if not option:
                return

            if option == MOVE:
                by_name = dict((i.name, i.workset_id) for i in remaining)
                target = forms.SelectFromList.show(
                    sorted(by_name.keys(), key=lambda n: n.lower()),
                    title=u"Move elements to...", multiselect=False,
                    button_name=u"Move and delete")
                if not target:
                    return
                target_id = by_name[target]
                msg = u"Delete:\n  - {}\n\n{} element(s) will be moved to '{}'.".format(
                    names_txt, total, target)
            else:
                msg = u"Delete:\n  - {}\n\nWARNING: {} element(s) will be DELETED from the model.".format(
                    names_txt, total)
        else:
            msg = u"Delete empty worksets:\n  - {}".format(names_txt)

        if not forms.alert(msg + u"\n\nContinue?", title="Delete worksets", yes=True, no=True):
            return

        def make_settings():
            if target_id is not None:
                return DeleteWorksetSettings(DeleteWorksetOption.MoveElementsToWorkset, target_id)
            s = DeleteWorksetSettings()
            s.DeleteWorksetOption = DeleteWorksetOption.DeleteAllElements
            return s

        deleted, failed = [], []
        t = Transaction(doc, "Delete Worksets")
        t.Start()
        try:
            for item in selected:
                settings = make_settings()
                if not WorksetTable.CanDeleteWorkset(doc, item.workset_id, settings):
                    failed.append(u"'{}': cannot be deleted (active workset, "
                                  u"in use by another user, or no permission)".format(item.name))
                    continue
                try:
                    WorksetTable.DeleteWorkset(doc, item.workset_id, settings)
                    deleted.append(item.name)
                except Exception as ex:
                    failed.append(u"'{}': {}".format(item.name, ex))
            t.Commit()
        except Exception as ex:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            forms.alert(u"Error while deleting:\n{}".format(ex), title="Worksets Creation")
            return

        self.load_existing(keep_pending=True)
        self.set_status(u"{} workset(s) deleted · {} error(s)".format(len(deleted), len(failed)))
        if failed:
            forms.alert(u"Errors:\n  - " + u"\n  - ".join(failed), title="Worksets Creation")

    def export_click(self, sender, args):
        path = forms.save_file(file_ext='json', default_name='worksets')
        if not path:
            return
        settings = get_visibility_settings()
        data = {
            "worksets": [
                {"name": ws.Name,
                 "visible_in_all_views": settings.IsWorksetVisible(ws.Id)}
                for ws in get_user_worksets()
            ]
        }
        try:
            with io.open(path, 'w', encoding='utf-8') as f:
                f.write(unicode(json.dumps(data, indent=2, ensure_ascii=False)))
            self.set_status(u"{} workset(s) exported.".format(len(data["worksets"])))
        except Exception as ex:
            forms.alert(u"Error while exporting:\n{}".format(ex), title="Worksets Creation")

    def import_click(self, sender, args):
        path = forms.pick_file(file_ext='json')
        if not path:
            return
        try:
            worksets = read_json_worksets(path)
        except Exception as ex:
            forms.alert(u"Error while reading the JSON:\n{}".format(ex), title="Worksets Creation")
            return

        lines = [u"{}; {}".format(name, 'true' if visible else 'false')
                 for name, visible in worksets]
        self.new_tb.Text = u"\n".join(lines)

        existing = set(ws.Name.lower() for ws in get_user_worksets())
        n_existing = sum(1 for name, _ in worksets if name.lower() in existing)
        self.set_status(u"{} imported for review · {} already exist in the model.".format(
            len(worksets), n_existing))


# ╔╦╗╔═╗╦╔╗╔
# ║║║╠═╣║║║║
# ╩ ╩╩ ╩╩╝╚╝
#==================================================
if not doc.IsWorkshared:
    forms.alert(u"This model is not workshared.\nEnable worksharing before using this tool.",
                title="Worksets Creation", exitscript=True)

WorksetsWindow().ShowDialog()
