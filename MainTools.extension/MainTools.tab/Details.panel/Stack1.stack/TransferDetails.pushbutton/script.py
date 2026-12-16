# -*- coding: utf-8 -*-
"""Copy drafting views (with all their 2D content) from another project
into the active project, keeping the browser organization parameters."""

__title__ = "Transfer\nDrafting Views"
__author__ = "BIM+A"

import os
import re
import time
import clr
clr.AddReference("RevitAPI")
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")

from Autodesk.Revit.DB import (
    FilteredElementCollector, View, ViewSheet, ViewDrafting, ViewType, ViewFamily,
    ViewFamilyType, ElementId, Element, BuiltInCategory, ElementTransformUtils,
    Transform, CopyPasteOptions, IDuplicateTypeNamesHandler, DuplicateTypeAction,
    Transaction, TransactionGroup, TransactionStatus, IFailuresPreprocessor,
    FailureSeverity, FailureProcessingResult, FailureResolutionType, Dimension,
    IndependentTag, SubTransaction, FamilyInstance, DocumentValidation, Family)
from System.Collections.Generic import List
from System.Windows import Visibility, FontWeights
from System.Windows.Controls import TreeViewItem, CheckBox

from pyrevit import forms, script

app = __revit__.Application
dest = __revit__.ActiveUIDocument.Document
output = script.get_output()

P_GROUP = "H+A_VST_ViewGroup"
P_SUB = "H+A_VST_ViewSubGroup"
NO_VALUE = "(no value)"

# categories never copied:
# - sketch lines come with their host element
# - "Constraints" = the hidden alignment locks (padlocks)
SKIP_CATEGORIES = set([int(BuiltInCategory.OST_SketchLines),
                       int(BuiltInCategory.OST_Constraints)])

# view marks (callouts, reference sections, elevation marks): they point to other
# views and can never be copied between projects -> skipped up front and counted
VIEW_MARK_CATEGORIES = set()
for _name in ("OST_Viewers", "OST_ElevationMarks", "OST_Elev"):
    _bic = getattr(BuiltInCategory, _name, None)
    if _bic is not None:
        VIEW_MARK_CATEGORIES.add(int(_bic))


# =====================================================================
# Helpers
# =====================================================================
def elem_name(e):
    try:
        return Element.Name.GetValue(e)
    except Exception:
        return e.Name


def param_text(el, name):
    p = el.LookupParameter(name)
    if p is None or not p.HasValue:
        return None
    v = p.AsString()
    if v is None:
        v = p.AsValueString()
    return v.strip() if v else None


def set_param_text(el, name, value):
    if value is None:
        return
    p = el.LookupParameter(name)
    if p is not None and not p.IsReadOnly:
        p.Set(value)


# =====================================================================
# 1. Source and destination
# =====================================================================
if dest.IsFamilyDocument:
    forms.alert("Open a project (not a family) to use as the destination.", exitscript=True)

# The source must be OPEN in Revit: this guarantees the current, synced version
# (cloud models on Autodesk Docs can't be picked from disk, and a .rvt on disk
# may be an old copy).
open_docs = {}
for d in app.Documents:
    if d.IsFamilyDocument or d.IsLinked or d.Equals(dest):
        continue
    open_docs[d.Title] = d

if not open_docs:
    forms.alert("Open the source project in Revit first.\n\n"
                "The source must be open in this Revit session "
                "(destination = active project: {}).".format(dest.Title),
                exitscript=True)

if len(open_docs) == 1:
    choice = list(open_docs.keys())[0]
else:
    choice = forms.CommandSwitchWindow.show(
        sorted(open_docs.keys()),
        message="Select the SOURCE project (destination = {}):".format(dest.Title))
    if not choice:
        script.exit()

src = open_docs[choice]
src_title = src.Title


# =====================================================================
# 2. Selection window
# =====================================================================
class Node(object):
    def __init__(self, item, cb, parent=None, view=None):
        self.item, self.cb, self.parent, self.view = item, cb, parent, view
        self.children = []


class TransferWindow(forms.WPFWindow):
    def __init__(self, xaml, src_doc, dest_doc, views):
        forms.WPFWindow.__init__(self, xaml)
        self.result = None
        self.roots = []
        self.leaves = []
        self.txt_source.Text = "Source:  {}".format(src_doc.Title)
        self.txt_dest.Text = "Destination:  {}  (active project)".format(dest_doc.Title)
        self.build_tree(views)

        self.txt_search.TextChanged += lambda s, e: self.apply_filter()
        self.btn_clear.Click += lambda s, e: self.clear_search()
        self.btn_check_all.Click += lambda s, e: self.check_all(True)
        self.btn_uncheck_all.Click += lambda s, e: self.check_all(False)
        self.btn_expand.Click += lambda s, e: self.expand_all(True)
        self.btn_collapse.Click += lambda s, e: self.expand_all(False)
        self.btn_copy.Click += self.copy_click
        self.btn_cancel.Click += lambda s, e: self.Close()
        self.update_count()

    # ---------- tree ----------
    def make_node(self, text, parent=None, view=None, bold=False):
        cb = CheckBox()
        cb.Content = text
        cb.IsChecked = False
        if bold:
            cb.FontWeight = FontWeights.SemiBold
        item = TreeViewItem()
        item.Header = cb
        node = Node(item, cb, parent, view)

        def handler(sender, args):
            self.on_click(node)
        cb.Click += handler
        if parent is None:
            self.tree.Items.Add(item)
            self.roots.append(node)
        else:
            parent.item.Items.Add(item)
            parent.children.append(node)
        return node

    def build_tree(self, views):
        data = {}
        for v in views:
            g = param_text(v, P_GROUP) or NO_VALUE
            s = param_text(v, P_SUB) or NO_VALUE
            data.setdefault(g, {}).setdefault(s, []).append(v)
        for g in sorted(data):
            subs = data[g]
            total = sum(len(x) for x in subs.values())
            gnode = self.make_node(u"{}  ({})".format(g, total), bold=True)
            for s in sorted(subs):
                snode = self.make_node(u"{}  ({})".format(s, len(subs[s])), parent=gnode)
                for v in sorted(subs[s], key=lambda x: x.Name.lower()):
                    leaf = self.make_node(u"{}    1:{}".format(v.Name, v.Scale), parent=snode, view=v)
                    leaf.name = v.Name.lower()
                    self.leaves.append(leaf)

    @staticmethod
    def visible(node):
        return node.item.Visibility == Visibility.Visible

    def set_down(self, node, value):
        node.cb.IsChecked = value
        for c in node.children:
            if self.visible(c):
                self.set_down(c, value)

    def refresh_up(self, node):
        while node is not None:
            states = set(c.cb.IsChecked for c in node.children)
            node.cb.IsChecked = states.pop() if len(states) == 1 else None
            node = node.parent

    def on_click(self, node):
        value = node.cb.IsChecked == True
        self.set_down(node, value)
        self.refresh_up(node.parent)
        self.update_count()

    def check_all(self, value):
        for r in self.roots:
            if self.visible(r):
                self.set_down(r, value)
                self.refresh_up(r)
        for leaf in self.leaves:
            self.refresh_up(leaf.parent)
        self.update_count()

    def expand_all(self, value):
        for r in self.roots:
            r.item.IsExpanded = value
            for s in r.children:
                s.item.IsExpanded = value

    # ---------- search ----------
    def clear_search(self):
        self.txt_search.Text = ""

    def apply_filter(self):
        text = (self.txt_search.Text or "").strip().lower()
        for r in self.roots:
            r_vis = False
            for s in r.children:
                s_vis = False
                for leaf in s.children:
                    ok = (not text) or (text in leaf.name)
                    leaf.item.Visibility = Visibility.Visible if ok else Visibility.Collapsed
                    s_vis = s_vis or ok
                s.item.Visibility = Visibility.Visible if s_vis else Visibility.Collapsed
                s.item.IsExpanded = bool(text) and s_vis
                r_vis = r_vis or s_vis
            r.item.Visibility = Visibility.Visible if r_vis else Visibility.Collapsed
            r.item.IsExpanded = bool(text) and r_vis

    # ---------- footer ----------
    def selected_views(self):
        return [l.view for l in self.leaves if l.cb.IsChecked == True]

    def update_count(self):
        self.txt_count.Text = "{} of {} views selected".format(
            len(self.selected_views()), len(self.leaves))

    def copy_click(self, sender, args):
        sel = self.selected_views()
        if not sel:
            forms.alert("No views selected.")
            return
        self.result = sel
        self.Close()


# =====================================================================
# 3. Copy
# =====================================================================
class UseDestinationTypes(IDuplicateTypeNamesHandler):
    def OnDuplicateTypeNamesFound(self, args):
        return DuplicateTypeAction.UseDestinationTypes


class HideWarnings(IFailuresPreprocessor):
    def PreprocessFailures(self, fa):
        for f in fa.GetFailureMessages():
            if f.GetSeverity() == FailureSeverity.Warning:
                fa.DeleteWarning(f)
        return FailureProcessingResult.Continue


class FailureCollector(IFailuresPreprocessor):
    """Hides warnings. Errors with an automatic fix (e.g. constraints not satisfied,
    invalid dimension references) are fixed and logged. Errors without a fix roll
    back this view only and keep the message."""
    def __init__(self):
        self.errors = []
        self.fixed = []

    def PreprocessFailures(self, fa):
        fatal = False
        resolved = False
        for f in fa.GetFailureMessages():
            sev = f.GetSeverity()
            if sev == FailureSeverity.Warning:
                fa.DeleteWarning(f)
                continue
            text = f.GetDescriptionText()
            if sev == FailureSeverity.Error and f.HasResolutions():
                try:
                    if f.HasResolutionOfType(FailureResolutionType.UnlockConstraints):
                        f.SetCurrentResolutionType(FailureResolutionType.UnlockConstraints)
                    fa.ResolveFailure(f)
                    self.fixed.append(text)
                    resolved = True
                    continue
                except Exception:
                    pass
            self.errors.append(text)
            fatal = True
        if fatal:
            return FailureProcessingResult.ProceedWithRollBack
        if resolved:
            return FailureProcessingResult.ProceedWithCommit
        return FailureProcessingResult.Continue


def summarize(messages):
    """'A; A; A; B' -> 'A (x3); B'"""
    out, seen = [], {}
    for m in messages:
        seen[m] = seen.get(m, 0) + 1
        if seen[m] == 1:
            out.append(m)
    return "; ".join(m if seen[m] == 1 else "{} (x{})".format(m, seen[m]) for m in out)


# ---------------------------------------------------------------------
# Temporary unlock of the SOURCE view (same as "Unconstrain View"),
# done BEFORE copying and rolled back afterwards: the source file is not changed.
# Unlocking after the copy is too late: Revit already solves the locks while
# pasting, which stretches/moves elements in the new project.
# ---------------------------------------------------------------------
def unlock_source_view(view, constraints_by_view):
    """Must run inside an open TransactionGroup on src (rolled back later).
    Returns (alignment locks removed, dimension locks removed)."""
    n_align = n_dim = 0
    t = Transaction(src, "Temp unlock (rolled back)")
    fho = t.GetFailureHandlingOptions()
    fho.SetFailuresPreprocessor(HideWarnings())
    t.SetFailureHandlingOptions(fho)
    t.Start()
    try:
        for i in constraints_by_view.get(view.Id.IntegerValue, []):
            el = src.GetElement(i)
            if el is None or el.GroupId != ElementId.InvalidElementId:
                continue
            if not DocumentValidation.CanDeleteElement(src, i):
                continue
            try:
                src.Delete(i)
                n_align += 1
            except Exception:
                pass
        for d in FilteredElementCollector(src, view.Id).OfClass(Dimension):
            if d.Category is None or d.Category.Id.IntegerValue == int(BuiltInCategory.OST_Constraints):
                continue
            try:
                if d.NumberOfSegments > 1:
                    for seg in d.Segments:
                        if seg.IsLocked:
                            seg.IsLocked = False
                            n_dim += 1
                elif d.IsLocked:
                    d.IsLocked = False
                    n_dim += 1
            except Exception:
                pass
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    return n_align, n_dim


def try_copy(sv, idlist, nv):
    cpo = CopyPasteOptions()
    cpo.SetDuplicateTypeNamesHandler(UseDestinationTypes())
    col = List[ElementId]()
    for i in idlist:
        col.Add(i)
    return list(ElementTransformUtils.CopyElements(sv, col, nv, Transform.Identity, cpo))


def attempt(sv, idlist, nv):
    """Copies inside a sub-transaction: keeps the copy if it works,
    undoes it if it fails. Returns the new ids, or None if it failed."""
    if not idlist:
        return []
    st = SubTransaction(dest)
    st.Start()
    try:
        res = try_copy(sv, idlist, nv)
        st.Commit()
        return res
    except Exception:
        st.RollBack()
        return None


def describe(e):
    cat = e.Category.Name if e.Category else "?"
    try:
        sym = e.Symbol
        return u"{}: {} : {}".format(cat, sym.FamilyName, elem_name(sym))
    except Exception:
        return u"{} (id {})".format(cat, e.Id.IntegerValue)


def type_key(e):
    """Identifies an element by category + family + type (or class, if it has no type)."""
    cat = e.Category.Name if e.Category else "?"
    tid = e.GetTypeId()
    if tid != ElementId.InvalidElementId:
        t = src.GetElement(tid)
        if t is not None:
            fam = getattr(t, "FamilyName", "") or ""
            return u"{}|{}|{}".format(cat, fam, elem_name(t))
    return u"{}|{}".format(cat, e.GetType().Name)


def missing_list(ids, bad):
    missing = {}
    for i in ids:
        if i.IntegerValue in bad:
            d = describe(src.GetElement(i))
            missing[d] = missing.get(d, 0) + 1
    return [d if n == 1 else u"{} (x{})".format(d, n) for d, n in sorted(missing.items())]


def copy_with_fallback(sv, ids, nv, suspects):
    """1) Copies everything at once (normal case).
    2) If Revit refuses, copies everything EXCEPT the 'suspects' (types that failed
       in earlier views), then tries the suspects alone, type by type: what copies,
       comes; what doesn't, is reported.
    3) Last resort: tests each element alone to find the culprits (slow) and adds
       their types to 'suspects', so the next views skip this step.
    Returns (new_ids, list of descriptions of elements NOT copied)."""
    ids = list(ids)
    res = attempt(sv, ids, nv)
    if res is not None:
        return res, []

    # dimensions and tags can't be tested alone (they need their references)
    dep, indep = set(), []
    for i in ids:
        e = src.GetElement(i)
        if isinstance(e, (Dimension, IndependentTag)):
            dep.add(i.IntegerValue)
        else:
            indep.append(i)

    # ---- step 2: everything except the known suspects ----
    groups = {}
    for i in indep:
        k = type_key(src.GetElement(i))
        if k in suspects:
            groups.setdefault(k, []).append(i)
    if groups:
        sus_ids = set(i.IntegerValue for grp in groups.values() for i in grp)
        rest = [i for i in ids if i.IntegerValue not in sus_ids]
        res = attempt(sv, rest, nv)
        if res is not None:
            new_ids = list(res)
            bad = set()
            for k, grp in groups.items():
                r = attempt(sv, grp, nv)          # whole type at once
                if r is not None:
                    new_ids += r
                    continue
                for i in grp:                      # one by one, only for this type
                    r = attempt(sv, [i], nv)
                    if r is None:
                        bad.add(i.IntegerValue)
                    else:
                        new_ids += r
            return new_ids, missing_list(ids, bad)

    # ---- step 3: last resort, element by element ----
    bad = set()
    for i in indep:
        st = SubTransaction(dest)
        st.Start()
        try:
            try_copy(sv, [i], nv)
            ok = True
        except Exception:
            ok = False
        st.RollBack()
        if not ok:
            bad.add(i.IntegerValue)

    # remember the failing types for the next views
    for i in indep:
        if i.IntegerValue in bad:
            suspects.add(type_key(src.GetElement(i)))

    good = [i for i in ids if i.IntegerValue not in bad]
    try:
        new_ids = try_copy(sv, good, nv)
    except Exception:
        # last try: without dimensions/tags
        good = [i for i in good if i.IntegerValue not in dep]
        new_ids = try_copy(sv, good, nv)
        bad |= dep

    return new_ids, missing_list(ids, bad)


def ids_to_copy(doc, view):
    """Returns (ids to copy, number of view marks/callouts skipped)."""
    ids = List[ElementId]()
    marks = 0
    for e in FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType():
        if e.Id == view.Id or e.OwnerViewId != view.Id:
            continue
        if e.Category is None:
            continue
        cat_id = e.Category.Id.IntegerValue
        if cat_id in VIEW_MARK_CATEGORIES:
            marks += 1
            continue
        if cat_id in SKIP_CATEGORIES:
            continue
        if e.GroupId != ElementId.InvalidElementId:
            continue   # group members come with their detail group
        if isinstance(e, FamilyInstance) and e.SuperComponent is not None:
            continue   # nested shared families come with their parent family
        ids.Add(e.Id)
    return ids, marks


def family_names_in_view(doc, view):
    names = set()
    for e in FilteredElementCollector(doc, view.Id).OfClass(FamilyInstance):
        try:
            names.add(e.Symbol.FamilyName)
        except Exception:
            pass
    return names


def renamed_families(src_names, dest_names):
    """Families that arrived with another name, e.g. DET_Concrete -> DET_Concrete1.
    Happens when the destination already has a DIFFERENT family with the same name."""
    out = []
    for n in sorted(dest_names - src_names):
        base = re.sub(r"[\s_\-]*\d+$", "", n)
        match = [s for s in src_names if s == base or re.sub(r"[\s_\-]*\d+$", "", s) == base]
        if match:
            out.append(u"family '{}' arrived as '{}' (destination already has a different "
                       u"version - reload the library family and check)".format(match[0], n))
        else:
            out.append(u"family '{}' is new and not in the source view - check".format(n))
    return out


def transfer(views):
    # destination info
    drafting_types = {}
    for t in FilteredElementCollector(dest).OfClass(ViewFamilyType):
        if t.ViewFamily == ViewFamily.Drafting:
            drafting_types[elem_name(t)] = t
    if not drafting_types:
        forms.alert("The destination project has no Drafting View type.", exitscript=True)
    default_type = sorted(drafting_types.items())[0][1]

    templates = {}
    used_names = set()
    for v in FilteredElementCollector(dest).OfClass(View):
        if isinstance(v, ViewSheet):
            continue
        if v.IsTemplate:
            templates[v.Name] = v.Id
        else:
            used_names.add(v.Name)

    # alignment locks of the source, per view (ids stay valid: every unlock is rolled back)
    constraints_by_view = {}
    for c in FilteredElementCollector(src).OfCategory(BuiltInCategory.OST_Constraints) \
            .WhereElementIsNotElementType():
        constraints_by_view.setdefault(c.OwnerViewId.IntegerValue, []).append(c.Id)

    copied, renamed, errors, review = [], [], [], []
    suspects = set()   # types that failed in earlier views (shared by all views)
    total = len(views)

    tg = TransactionGroup(dest, "Transfer Drafting Views")
    tg.Start()
    with forms.ProgressBar(title="Copying views... ({value} of {max_value})",
                           cancellable=True) as pb:
        for i, sv in enumerate(views):
            if pb.cancelled:
                errors.append((sv.Name, "Cancelled by user"))
                continue
            pb.update_progress(i, total)

            # 1) unlock the SOURCE view temporarily (rolled back in 'finally')
            src_tg = TransactionGroup(src, "Transfer Drafting Views - temp unlock")
            src_tg.Start()
            src_unlock = None
            try:
                src_unlock = unlock_source_view(sv, constraints_by_view)
            except Exception as ex:
                src_unlock = ex

            fc = FailureCollector()
            t = Transaction(dest, "Transfer view: " + sv.Name)
            fho = t.GetFailureHandlingOptions()
            fho.SetFailuresPreprocessor(fc)
            fho.SetClearAfterRollback(True)
            t.SetFailureHandlingOptions(fho)
            t.Start()
            try:
                # view type with the same name as the source, if it exists
                vtype = drafting_types.get(elem_name(src.GetElement(sv.GetTypeId())), default_type)
                nv = ViewDrafting.Create(dest, vtype.Id)

                # name (suffix _1, _2... if it already exists)
                final = None
                for n in range(0, 500):
                    cand = sv.Name if n == 0 else "{}_{}".format(sv.Name, n)
                    if cand in used_names:
                        continue
                    try:
                        nv.Name = cand
                        final = cand
                        break
                    except Exception:
                        used_names.add(cand)
                if final is None:
                    raise Exception("Could not find a free view name")

                # template / scale / detail level
                nv.ViewTemplateId = ElementId.InvalidElementId
                nv.Scale = sv.Scale
                try:
                    nv.DetailLevel = sv.DetailLevel
                except Exception:
                    pass
                if sv.ViewTemplateId != ElementId.InvalidElementId:
                    tname = src.GetElement(sv.ViewTemplateId).Name
                    if tname in templates:
                        nv.ViewTemplateId = templates[tname]

                # browser organization
                set_param_text(nv, P_GROUP, param_text(sv, P_GROUP))
                set_param_text(nv, P_SUB, param_text(sv, P_SUB))

                # 2) 2D content of the (now unlocked) source view
                #    (families/types are loaded automatically;
                #    same-name types always use the destination version)
                ids, marks = ids_to_copy(src, sv)
                unlocked = 0
                missing = []
                if ids.Count:
                    new_ids, missing = copy_with_fallback(sv, ids, nv, suspects)
                    # safety net: unlock any dimension that still came locked
                    for nid in new_ids:
                        d = dest.GetElement(nid)
                        if isinstance(d, Dimension):
                            try:
                                if d.IsLocked:
                                    d.IsLocked = False
                                    unlocked += 1
                            except Exception:
                                pass

                status = t.Commit()
                if status != TransactionStatus.Committed:
                    errors.append((sv.Name, summarize(fc.errors) or "Transaction rolled back"))
                    continue
                used_names.add(final)
                notes = []     # information only
                issues = []    # anything here sends the view to NEEDS REVIEW
                if isinstance(src_unlock, tuple):
                    if src_unlock[0] or src_unlock[1]:
                        notes.append("unlocked before copy: {} alignment, {} dimension lock(s)"
                                     .format(src_unlock[0], src_unlock[1]))
                elif src_unlock is not None:
                    issues.append(u"source could not be unlocked ({}) - copied WITH locks, "
                                  u"check for stretched elements".format(src_unlock))
                if missing:
                    issues.append(u"NOT copied: " + u"; ".join(missing))
                if fc.fixed:
                    issues.append(u"Revit auto-fixed (elements may have moved or dimensions "
                                  u"been deleted): " + summarize(fc.fixed))
                if unlocked:
                    issues.append("{} dimension(s) still came locked and were unlocked after "
                                  "the copy - check positions".format(unlocked))
                issues += renamed_families(family_names_in_view(src, sv),
                                           family_names_in_view(dest, nv))
                if issues:
                    review.append((nv.Id, final, issues))
                copied.append((final, ids.Count, marks or "-",
                               "NEEDS REVIEW" if issues else "OK", "; ".join(notes) or "-"))
                if final != sv.Name:
                    renamed.append((sv.Name, final))
            except Exception as ex:
                if t.HasStarted() and not t.HasEnded():
                    t.RollBack()
                errors.append((sv.Name, str(ex)))
            finally:
                # 3) undo the temporary unlock: the source file stays exactly as it was
                try:
                    src_tg.RollBack()
                except Exception:
                    pass
        pb.update_progress(total, total)
    tg.Assimilate()
    return copied, renamed, errors, review


# =====================================================================
# Run
# =====================================================================
src_views = [v for v in FilteredElementCollector(src).OfClass(ViewDrafting)
             if not v.IsTemplate and v.ViewType == ViewType.DraftingView]
if not src_views:
    forms.alert("No drafting views found in '{}'.".format(src.Title), exitscript=True)

xaml = os.path.join(os.path.dirname(__file__), "ui.xaml")
win = TransferWindow(xaml, src, dest, src_views)
win.ShowDialog()
selection = win.result
if not selection:
    script.exit()

t0 = time.time()
copied, renamed, errors, review = transfer(selection)
elapsed = time.time() - t0


# =====================================================================
# 4. Report
# =====================================================================
output.print_md("## Transfer Drafting Views")
output.print_md("**Source:** {}  \n**Destination:** {}".format(src_title, dest.Title))
output.print_md("**Copied:** {}  |  **OK:** {}  |  **NEEDS REVIEW:** {}  |  **Renamed with suffix:** {}  |  **Errors (not copied):** {}".format(
    len(copied), len(copied) - len(review), len(review), len(renamed), len(errors)))
output.print_md("**Copy time:** {:.0f} s  ({:.1f} s per view)  |  **Callouts / view marks skipped:** {}".format(
    elapsed, elapsed / max(len(copied) + len(errors), 1),
    sum(c[2] for c in copied if c[2] != "-")))

if review:
    output.print_md("### NEEDS REVIEW ({})".format(len(review)))
    print("These views were copied, but something was not 100%. "
          "Click the name to open the view:")
    for vid, name, issues in review:
        output.print_md("---")
        print(output.linkify(vid, name))
        for it in issues:
            output.print_md(u"- {}".format(it))

if errors:
    output.print_md("### Errors - NOT copied ({})".format(len(errors)))
    output.print_table([[a, b] for a, b in errors], columns=["View", "Error"])

if renamed:
    output.print_md("### Renamed")
    print("The following views were added with a suffix because a view "
          "with the same name already exists:")
    output.print_table([[a, b] for a, b in renamed], columns=["Original name", "New name"])

if copied:
    output.print_md("### All copied views")
    output.print_table([list(c) for c in copied],
                       columns=["View", "Elements copied", "Callouts skipped", "Status", "Notes"])
