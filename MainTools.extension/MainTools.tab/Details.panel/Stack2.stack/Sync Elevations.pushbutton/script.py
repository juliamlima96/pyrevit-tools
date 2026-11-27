# -*- coding: utf-8 -*-

from pyrevit import revit, DB, forms, script
from System.Collections.Generic import List


doc = revit.doc


# ============================================================
# HELPERS
# ============================================================

def id_value(eid):
    try:
        return eid.Value
    except:
        return eid.IntegerValue


def valid_id(eid):
    if eid is None:
        return False

    try:
        return id_value(eid) != id_value(DB.ElementId.InvalidElementId)
    except:
        return False


def id_collection(ids):
    result = List[DB.ElementId]()

    for eid in ids:
        result.Add(eid)

    return result


def clean_text(value):
    if value is None:
        return ""

    try:
        return value.strip()
    except:
        return str(value).strip()


# ============================================================
# VIEWPORT / SHEET
# ============================================================

def get_viewports(sheet):

    result = []

    for vp_id in sheet.GetAllViewports():

        vp = doc.GetElement(vp_id)

        if vp:
            result.append(vp)

    return result


def viewport_view(vp):

    try:
        return doc.GetElement(vp.ViewId)
    except:
        return None


def is_plan(view):

    return (
        view is not None
        and isinstance(view, DB.ViewPlan)
        and not view.IsTemplate
    )


def is_elevation(view):

    if view is None:
        return False

    try:
        return view.ViewType == DB.ViewType.Elevation
    except:
        return False


# ============================================================
# CHOOSE SHEET
# ============================================================

def choose_sheet():

    active = doc.ActiveView


    if isinstance(active, DB.ViewSheet):

        use_current = forms.alert(
            "Usar a Sheet atualmente aberta?\n\n"
            "{} - {}".format(
                active.SheetNumber,
                active.Name
            ),
            title="Sync Elevations",
            yes=True,
            no=True
        )

        if use_current:
            return active


    sheets = list(
        DB.FilteredElementCollector(doc)
        .OfClass(DB.ViewSheet)
        .WhereElementIsNotElementType()
    )


    options = []


    for sheet in sheets:

        try:
            if sheet.IsPlaceholder:
                continue
        except:
            pass


        label = "{} | {}".format(
            sheet.SheetNumber,
            sheet.Name
        )


        options.append(
            (label, sheet)
        )


    if not options:

        forms.alert(
            "Nenhuma Sheet encontrada.",
            title="Sync Elevations"
        )

        script.exit()


    options.sort(
        key=lambda x: x[0].lower()
    )


    selected = forms.SelectFromList.show(
        [x[0] for x in options],
        title="Selecione a Sheet",
        button_name="Selecionar",
        multiselect=False
    )


    if not selected:
        script.exit()


    for label, sheet in options:

        if label == selected:
            return sheet


    script.exit()


# ============================================================
# CHOOSE KEYPLAN
# ============================================================

def choose_keyplan(sheet):

    options = []


    for vp in get_viewports(sheet):

        view = viewport_view(vp)

        if is_plan(view):

            options.append(
                (
                    view.Name,
                    view
                )
            )


    if not options:

        forms.alert(
            "Nao encontrei plantas nesta Sheet.",
            title="Sync Elevations"
        )

        script.exit()


    options.sort(
        key=lambda x: x[0].lower()
    )


    if len(options) == 1:
        return options[0][1]


    selected = forms.SelectFromList.show(
        [x[0] for x in options],
        title="Selecione o Keyplan / Planta",
        button_name="Selecionar",
        multiselect=False
    )


    if not selected:
        script.exit()


    for label, view in options:

        if label == selected:
            return view


    script.exit()


# ============================================================
# VIEWS PLACED ON CURRENT SHEET
# ============================================================

def get_views_on_sheet(sheet):

    result = set()


    for vp in get_viewports(sheet):

        try:
            result.add(
                id_value(vp.ViewId)
            )
        except:
            pass


    return result


# ============================================================
# ALL ELEVATION VIEWS IN PROJECT
# ============================================================

def get_all_elevation_views():

    result_by_name = {}


    views = (
        DB.FilteredElementCollector(doc)
        .OfClass(DB.View)
        .WhereElementIsNotElementType()
    )


    for view in views:

        try:

            if view.IsTemplate:
                continue

        except:
            pass


        if not is_elevation(view):
            continue


        try:

            result_by_name[
                clean_text(view.Name)
            ] = view

        except:
            pass


    return result_by_name


# ============================================================
# MARKERS
# ============================================================

def get_markers(view):

    return list(
        DB.FilteredElementCollector(
            doc,
            view.Id
        )
        .OfClass(DB.ElevationMarker)
        .WhereElementIsNotElementType()
    )


def marker_view_ids(marker):

    result = []


    try:
        count = marker.MaximumViewCount
    except:
        count = 4


    for index in range(count):

        try:

            vid = marker.GetViewId(index)

            if valid_id(vid):
                result.append(vid)

        except:
            pass


    return result


# ============================================================
# VIEWERS
# ============================================================

def get_viewers(view):

    return list(
        DB.FilteredElementCollector(
            doc,
            view.Id
        )
        .OfCategory(
            DB.BuiltInCategory.OST_Viewers
        )
        .WhereElementIsNotElementType()
    )


def viewer_sheet_number(viewer):

    try:

        param = viewer.get_Parameter(
            DB.BuiltInParameter.VIEWER_SHEET_NUMBER
        )


        if param:

            value = param.AsString()

            if value:
                return clean_text(value)

    except:
        pass


    return ""


def viewer_name(viewer):

    try:
        return clean_text(viewer.Name)
    except:
        return ""


# ============================================================
# MAIN
# ============================================================

sheet = choose_sheet()

keyplan = choose_keyplan(
    sheet
)


current_sheet_number = clean_text(
    sheet.SheetNumber
)


views_on_sheet = get_views_on_sheet(
    sheet
)


all_elevations_by_name = get_all_elevation_views()


markers = get_markers(
    keyplan
)


viewers = get_viewers(
    keyplan
)


# ============================================================
# ANALYZE MARKERS FIRST
# ============================================================

markers_to_keep = []

markers_to_hide = []


# Names of ALL elevation views that belong to a marker
# that we decided to KEEP.
#
# This protects the whole tag when at least one elevation
# of that marker belongs to the current Sheet.
protected_view_names = set()


for marker in markers:

    hosted_ids = marker_view_ids(
        marker
    )


    belongs_to_current_sheet = False

    hosted_names = []


    for vid in hosted_ids:

        view = doc.GetElement(
            vid
        )


        if not view:
            continue


        try:

            hosted_names.append(
                clean_text(view.Name)
            )

        except:
            pass


        if id_value(vid) in views_on_sheet:

            belongs_to_current_sheet = True


    # --------------------------------------------------------
    # AT LEAST ONE VIEW ON CURRENT SHEET
    #
    # KEEP THE WHOLE MARKER
    # --------------------------------------------------------

    if belongs_to_current_sheet:

        markers_to_keep.append(
            marker
        )


        for name in hosted_names:

            protected_view_names.add(
                name
            )


    # --------------------------------------------------------
    # NONE OF THIS MARKER'S VIEWS ON CURRENT SHEET
    # --------------------------------------------------------

    else:

        try:

            if marker.CanBeHidden(
                keyplan
            ):

                markers_to_hide.append(
                    marker.Id
                )

        except:
            pass


# ============================================================
# ANALYZE OST_VIEWERS
# ============================================================

viewers_to_keep = []

viewers_to_hide = []

ignored_non_elevation_viewers = []


for viewer in viewers:

    name = viewer_name(
        viewer
    )


    sheet_number = viewer_sheet_number(
        viewer
    )


    # --------------------------------------------------------
    # Only touch viewers that can be associated with an
    # Elevation View.
    #
    # This prevents the script from hiding Sections,
    # Callouts, etc.
    # --------------------------------------------------------

    associated_elevation = None


    if name in all_elevations_by_name:

        associated_elevation = (
            all_elevations_by_name[name]
        )


    if associated_elevation is None:

        ignored_non_elevation_viewers.append(
            viewer
        )

        continue


    # --------------------------------------------------------
    # If this viewer belongs to a marker where ANY elevation
    # is on the current Sheet:
    #
    # KEEP THE WHOLE TAG.
    # --------------------------------------------------------

    if name in protected_view_names:

        viewers_to_keep.append(
            viewer
        )

        continue


    # --------------------------------------------------------
    # Strongest check:
    # actual associated View is placed on current Sheet.
    # --------------------------------------------------------

    try:

        if id_value(
            associated_elevation.Id
        ) in views_on_sheet:

            viewers_to_keep.append(
                viewer
            )

            continue

    except:
        pass


    # --------------------------------------------------------
    # Second check:
    # Sheet Number displayed by the Viewer itself.
    #
    # This is important for reference / special elevations.
    # --------------------------------------------------------

    if (
        sheet_number
        and sheet_number != "-"
        and sheet_number == current_sheet_number
    ):

        viewers_to_keep.append(
            viewer
        )

        continue


    # --------------------------------------------------------
    # NOT CURRENT SHEET -> HIDE
    # --------------------------------------------------------

    try:

        if viewer.CanBeHidden(
            keyplan
        ):

            viewers_to_hide.append(
                viewer.Id
            )

    except:
        pass


# ============================================================
# REMOVE DUPLICATES
# ============================================================

ids_to_hide_dict = {}


for eid in markers_to_hide:

    ids_to_hide_dict[
        id_value(eid)
    ] = eid


for eid in viewers_to_hide:

    ids_to_hide_dict[
        id_value(eid)
    ] = eid


all_ids_to_hide = list(
    ids_to_hide_dict.values()
)


# ============================================================
# PREVIEW
# ============================================================

message = (
    "Sheet:\n"
    "{0} - {1}\n\n"
    "Keyplan:\n"
    "{2}\n\n"
    "Elevation Markers encontrados: {3}\n"
    "Markers mantidos: {4}\n"
    "Markers a ocultar: {5}\n\n"
    "Elevation Viewers encontrados: {6}\n"
    "Viewers mantidos: {7}\n"
    "Viewers a ocultar: {8}\n\n"
    "Total de elementos a ocultar: {9}\n\n"
    "Continuar?"
).format(
    sheet.SheetNumber,
    sheet.Name,
    keyplan.Name,
    len(markers),
    len(markers_to_keep),
    len(markers_to_hide),
    len(viewers),
    len(viewers_to_keep),
    len(viewers_to_hide),
    len(all_ids_to_hide)
)


confirm = forms.alert(
    message,
    title="Sync Elevations",
    yes=True,
    no=True
)


if not confirm:
    script.exit()


# ============================================================
# APPLY
# ============================================================

with revit.Transaction(
    "Sync Elevations - {}".format(
        sheet.SheetNumber
    )
):

    if all_ids_to_hide:

        keyplan.HideElements(
            id_collection(
                all_ids_to_hide
            )
        )


# ============================================================
# RESULT
# ============================================================

forms.alert(
    "Concluido!\n\n"
    "Sheet:\n"
    "{0} - {1}\n\n"
    "Keyplan:\n"
    "{2}\n\n"
    "Markers mantidos: {3}\n"
    "Markers ocultados: {4}\n"
    "Viewers mantidos: {5}\n"
    "Viewers ocultados: {6}".format(
        sheet.SheetNumber,
        sheet.Name,
        keyplan.Name,
        len(markers_to_keep),
        len(markers_to_hide),
        len(viewers_to_keep),
        len(viewers_to_hide)
    ),
    title="Sync Elevations"
)