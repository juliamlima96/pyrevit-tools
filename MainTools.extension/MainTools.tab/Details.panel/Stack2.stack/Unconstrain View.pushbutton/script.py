# -*- coding: utf-8 -*-
"""Remove constraints from views: alignment locks (padlocks) and locked
dimensions. Optional: remove EQ from dimensions and unpin elements."""

__title__ = "Unconstrain\nView"
__author__ = "BIM+A"

import clr
clr.AddReference("RevitAPI")

from Autodesk.Revit.DB import (
    FilteredElementCollector, BuiltInCategory, Dimension, View, ViewSheet, ViewType,
    ElementId, Transaction, IFailuresPreprocessor, FailureSeverity,
    FailureProcessingResult, DocumentValidation)
from System.Collections.Generic import List

from pyrevit import forms, script

doc = __revit__.ActiveUIDocument.Document
active = __revit__.ActiveUIDocument.ActiveView
output = script.get_output()

ACTIVE = "Active view"
SELECT = "Select views..."
OPT_EQ = "Also remove EQ from dimensions"
OPT_PIN = "Also unpin elements"


# =====================================================================
# 1. Options
# =====================================================================
res = forms.CommandSwitchWindow.show(
    [ACTIVE, SELECT],
    switches={OPT_EQ: False, OPT_PIN: False},
    message="Remove alignment locks and dimension locks from:")
if not res or not res[0]:
    script.exit()
choice, switches = res
switches = switches or {}


def is_valid_view(v):
    return (isinstance(v, View) and not v.IsTemplate and not isinstance(v, ViewSheet)
            and v.ViewType not in (ViewType.Schedule, ViewType.ProjectBrowser,
                                   ViewType.SystemBrowser, ViewType.Internal))


if choice == ACTIVE:
    if not is_valid_view(active):
        forms.alert("The active view can't be used. Open a drafting/detail view first.",
                    exitscript=True)
    views = [active]
else:
    views = forms.select_views(title="Select views to unconstrain",
                               filterfunc=is_valid_view, use_selection=True)
    if not views:
        script.exit()

remove_eq = switches.get(OPT_EQ, False)
unpin = switches.get(OPT_PIN, False)


# =====================================================================
# 2. Unconstrain
# =====================================================================
class HideWarnings(IFailuresPreprocessor):
    def PreprocessFailures(self, fa):
        for f in fa.GetFailureMessages():
            if f.GetSeverity() == FailureSeverity.Warning:
                fa.DeleteWarning(f)
        return FailureProcessingResult.Continue


# alignment locks are hidden "Constraints" elements owned by the view
constraints_by_view = {}
for c in FilteredElementCollector(doc).OfCategory(BuiltInCategory.OST_Constraints) \
        .WhereElementIsNotElementType():
    constraints_by_view.setdefault(c.OwnerViewId.IntegerValue, []).append(c.Id)


def unlock_dimension(d):
    """Returns (unlocked, eq_removed)."""
    unlocked = eq = 0
    try:
        if d.NumberOfSegments > 1:
            for seg in d.Segments:
                if seg.IsLocked:
                    seg.IsLocked = False
                    unlocked += 1
        elif d.IsLocked:
            d.IsLocked = False
            unlocked += 1
    except Exception:
        pass
    if remove_eq:
        try:
            if d.NumberOfSegments > 1 and d.AreSegmentsEqual:
                d.AreSegmentsEqual = False
                eq += 1
        except Exception:
            pass
    return unlocked, eq


rows = []
errors = []

t = Transaction(doc, "Unconstrain View")
fho = t.GetFailureHandlingOptions()
fho.SetFailuresPreprocessor(HideWarnings())
t.SetFailureHandlingOptions(fho)
t.Start()
try:
    for v in views:
        n_align = n_dim = n_eq = n_pin = 0
        kept = {}
        try:
            # 1. alignment locks
            # one by one: deleting one lock can already delete another
            for i in constraints_by_view.get(v.Id.IntegerValue, []):
                el = doc.GetElement(i)
                if el is None:
                    continue
                if el.GroupId != ElementId.InvalidElementId:
                    reason = "inside a detail group (ungroup first)"
                elif not DocumentValidation.CanDeleteElement(doc, i):
                    reason = "protected by Revit"
                else:
                    reason = None
                    try:
                        doc.Delete(i)
                        n_align += 1
                    except Exception:
                        reason = "protected by Revit"
                if reason:
                    kept[reason] = kept.get(reason, 0) + 1

            # 2. dimension locks (+ EQ)
            for d in FilteredElementCollector(doc, v.Id).OfClass(Dimension):
                if d.Category is None or d.Category.Id.IntegerValue == int(BuiltInCategory.OST_Constraints):
                    continue
                a, b = unlock_dimension(d)
                n_dim += a
                n_eq += b

            # 3. pins (only elements that belong to this view)
            if unpin:
                for e in FilteredElementCollector(doc, v.Id).WhereElementIsNotElementType():
                    try:
                        if e.OwnerViewId == v.Id and e.Pinned:
                            e.Pinned = False
                            n_pin += 1
                    except Exception:
                        pass

            kept_txt = ", ".join("{} {}".format(n, r) for r, n in kept.items()) or "-"
            rows.append([v.Name, n_align, n_dim, n_eq if remove_eq else "-",
                         n_pin if unpin else "-", kept_txt])
        except Exception as ex:
            errors.append([v.Name, str(ex)])
    t.Commit()
except Exception as ex:
    t.RollBack()
    forms.alert("Something went wrong, nothing was changed:\n\n{}".format(ex), exitscript=True)


# =====================================================================
# 3. Report
# =====================================================================
if len(views) == 1 and rows and not errors:
    r = rows[0]
    msg = "Done!\n\nAlignment locks removed: {}\nDimension locks removed: {}".format(r[1], r[2])
    if r[5] != "-":
        msg += "\nLocks kept: {}".format(r[5])
    if remove_eq:
        msg += "\nEQ removed: {}".format(r[3])
    if unpin:
        msg += "\nElements unpinned: {}".format(r[4])
    forms.alert(msg, title="Unconstrain View")
else:
    output.print_md("## Unconstrain View")
    if rows:
        output.print_table(rows, columns=["View", "Alignment locks removed",
                                          "Dimension locks removed", "EQ removed", "Unpinned",
                                          "Locks kept (can't be removed)"])
    if errors:
        output.print_md("### Errors")
        output.print_table(errors, columns=["View", "Error"])
