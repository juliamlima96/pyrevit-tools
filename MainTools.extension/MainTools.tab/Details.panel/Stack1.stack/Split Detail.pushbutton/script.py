# -*- coding: utf-8 -*-
"""Split Detail to Drafting View

Copies ONE detail from a large drafting view into its own new drafting view.

How to use:
  1. Open the big drafting view (not the sheet).
  2. Window-select everything that belongs to one detail: lines, regions,
     detail items, text, dimensions, tags.
  3. Click the button. The detail title (red text) is offered as the view
     name; edit it if needed.

The new view gets the same view type, scale and detail level as the source,
and the elements keep their exact position. The originals are left untouched.

Revit 2022+ / pyRevit (IronPython engine).
"""

__title__ = "Split\nDetail"
__author__ = "BIM+A"

from System.Collections.Generic import List

from pyrevit import revit, DB, forms, script

doc = revit.doc
uidoc = revit.uidoc
output = script.get_output()

ILLEGAL_VIEW_CHARS = '\\:{}[]|;<>?`~'


class UseDestinationTypes(DB.IDuplicateTypeNamesHandler):
    def OnDuplicateTypeNamesFound(self, args):
        return DB.DuplicateTypeAction.UseDestinationTypes


def clean_view_name(text):
    text = " ".join((text or "").split())
    for ch in ILLEGAL_VIEW_CHARS:
        text = text.replace(ch, "-")
    return text.strip()


def is_red(text_note):
    """True if the text note's type uses a reddish colour."""
    try:
        text_type = doc.GetElement(text_note.GetTypeId())
        value = text_type.get_Parameter(DB.BuiltInParameter.LINE_COLOR).AsInteger()
        r, g, b = value & 0xFF, (value >> 8) & 0xFF, (value >> 16) & 0xFF
        return r > 150 and g < 120 and b < 120
    except Exception:
        return False


def text_top(view, text_note):
    box = text_note.get_BoundingBox(view)
    return box.Max.Y if box is not None else 0.0


def suggested_name(view, elements):
    """Use the red title text in the selection, top-most first."""
    notes = [el for el in elements if isinstance(el, DB.TextNote)]
    red = [n for n in notes if is_red(n)]
    pool = red or notes
    if not pool:
        return ""
    pool.sort(key=lambda n: text_top(view, n), reverse=True)
    lines = [ln.strip() for n in pool[:2] for ln in n.Text.splitlines() if ln.strip()]
    return clean_view_name(" ".join(lines[:2]))


def unique_view_name(name):
    existing = set(v.Name for v in DB.FilteredElementCollector(doc).OfClass(DB.View))
    if name not in existing:
        return name
    n = 2
    while "{} ({})".format(name, n) in existing:
        n += 1
    return "{} ({})".format(name, n)


def main():
    view = doc.ActiveView
    if view.ViewType != DB.ViewType.DraftingView:
        forms.alert("Open the drafting view that holds the details first "
                    "(not the sheet).", exitscript=True)

    ids = list(uidoc.Selection.GetElementIds())
    elements = [doc.GetElement(i) for i in ids]
    elements = [el for el in elements
                if el is not None and el.OwnerViewId == view.Id]
    if not elements:
        forms.alert("Window-select the elements of ONE detail first.",
                    exitscript=True)

    name = forms.ask_for_string(
        default=suggested_name(view, elements),
        prompt="Name of the new drafting view",
        title="Split Detail")
    name = clean_view_name(name)
    if not name:
        script.exit()
    name = unique_view_name(name)

    options = DB.CopyPasteOptions()
    options.SetDuplicateTypeNamesHandler(UseDestinationTypes())
    copy_ids = List[DB.ElementId]([el.Id for el in elements])

    with revit.Transaction("Split detail to drafting view"):
        new_view = DB.ViewDrafting.Create(doc, view.GetTypeId())
        new_view.Name = name
        new_view.Scale = view.Scale
        try:
            new_view.DetailLevel = view.DetailLevel
        except Exception:
            pass
        copied = DB.ElementTransformUtils.CopyElements(
            view, copy_ids, new_view, DB.Transform.Identity, options)

    uidoc.ActiveView = new_view

    missing = len(elements) - len(copied)
    if missing > 0:
        output.print_md("## Split Detail")
        output.print_md("**{}**: {} of {} elements copied. Revit merges or "
                        "drops some dependent elements (for example tags "
                        "whose host was not selected), so check the new view."
                        .format(name, len(copied), len(elements)))


main()
