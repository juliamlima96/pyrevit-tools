# -*- coding: utf-8 -*-
"""Calcula o U (ISO 6946) dos detail items com U_Layer e grava nas tabelas.
Shift+clique: escolher outro Excel (Biblioteca_Materiais_U.xlsx)."""

__title__ = "Calculate\nU-Value"
__author__ = "BIM+A"

import os
import clr
clr.AddReference("RevitAPI")
clr.AddReference("System.IO.Compression")
clr.AddReference("System.Xml")

from Autodesk.Revit.DB import (FilteredElementCollector, ViewSchedule, SectionType,
                               Color, FamilyInstance, UnitUtils, UnitTypeId,
                               BuiltInParameter, BuiltInCategory, Transaction)
from System.IO import FileStream, FileMode, FileAccess, FileShare, MemoryStream, StreamReader
from System.IO.Compression import ZipArchive, ZipArchiveMode
from System.Xml import XmlDocument, XmlNamespaceManager

from pyrevit import script, forms

doc = __revit__.ActiveUIDocument.Document
output = script.get_output()

try:
    from pyrevit import EXEC_PARAMS
    SHIFT = EXEC_PARAMS.config_mode
except Exception:
    SHIFT = False


# =====================================================================
# 0. Achar o Excel (lembra o caminho escolhido por cada usuario)
# =====================================================================
CAMINHO_PADRAO = os.path.join(
    os.environ.get("USERPROFILE", ""), "OneDrive - BIM plus A", "bim+A - Documents",
    "Libraries", "BIM+A -Tools and Standards", "00. Standard Details", "U Values",
    "Biblioteca_Materiais_U.xlsx")

cfg = script.get_config()
excel = cfg.get_option("excel_path", "")

if SHIFT or not (excel and os.path.exists(excel)):
    if not SHIFT and os.path.exists(CAMINHO_PADRAO):
        excel = CAMINHO_PADRAO
    else:
        excel = forms.pick_file(file_ext="xlsx", title="Select Biblioteca_Materiais_U.xlsx")
        if not excel:
            script.exit()
    cfg.excel_path = excel
    script.save_config()


# =====================================================================
# 1. Ler o Excel (sem Dynamo e sem bibliotecas extras; funciona com o Excel aberto)
# =====================================================================
NS_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
NS_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
NS_PKG = "http://schemas.openxmlformats.org/package/2006/relationships"


def _xml(zipa, nome):
    entry = zipa.GetEntry(nome)
    if entry is None:
        return None
    sr = StreamReader(entry.Open())
    try:
        txt = sr.ReadToEnd()
    finally:
        sr.Close()
    x = XmlDocument()
    x.LoadXml(txt)
    return x


def _ns(x):
    ns = XmlNamespaceManager(x.NameTable)
    ns.AddNamespace("m", NS_MAIN)
    ns.AddNamespace("p", NS_PKG)
    return ns


def _col(ref):
    n = 0
    for ch in ref:
        if ch.isalpha():
            n = n * 26 + (ord(ch.upper()) - 64)
        else:
            break
    return n - 1


def ler_excel(caminho, abas):
    """Devolve {nome_aba: [[linha], [linha], ...]}, como o Data.OpenXMLImportExcel."""
    fs = FileStream(caminho, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)
    ms = MemoryStream()
    try:
        fs.CopyTo(ms)
    finally:
        fs.Close()
    ms.Position = 0
    z = ZipArchive(ms, ZipArchiveMode.Read)

    # textos compartilhados
    compart = []
    sst = _xml(z, "xl/sharedStrings.xml")
    if sst is not None:
        for si in sst.SelectNodes("//m:si", _ns(sst)):
            compart.append(si.InnerText)

    # nome da aba -> arquivo xml da aba
    wb = _xml(z, "xl/workbook.xml")
    rels = _xml(z, "xl/_rels/workbook.xml.rels")
    alvo = {}
    for r in rels.SelectNodes("//p:Relationship", _ns(rels)):
        t = r.GetAttribute("Target")
        alvo[r.GetAttribute("Id")] = t.lstrip("/") if t.startswith("/") else "xl/" + t
    arq_aba = {}
    for s in wb.SelectNodes("//m:sheet", _ns(wb)):
        arq_aba[s.GetAttribute("name").strip().upper()] = alvo.get(s.GetAttribute("id", NS_REL))

    resultado = {}
    for aba in abas:
        arq = arq_aba.get(aba.upper())
        x = _xml(z, arq) if arq else None
        if x is None:
            resultado[aba] = None
            continue
        ns = _ns(x)
        linhas = []
        for row in x.SelectNodes("//m:sheetData/m:row", ns):
            linha = []
            for c in row.SelectNodes("m:c", ns):
                i = _col(c.GetAttribute("r"))
                tipo = c.GetAttribute("t")
                v = c.SelectSingleNode("m:v", ns)
                v = v.InnerText if v is not None else None
                if tipo == "s" and v is not None:
                    val = compart[int(v)]
                elif tipo == "inlineStr":
                    val = c.InnerText
                elif tipo in ("str", "e"):
                    val = v
                elif tipo == "b":
                    val = v == "1"
                elif v is None:
                    val = None
                else:
                    try:
                        val = float(v)
                        if val == int(val):
                            val = int(val)
                    except Exception:
                        val = v
                while len(linha) < i:
                    linha.append(None)
                linha.append(val)
            linhas.append(linha)
        resultado[aba] = linhas
    z.Dispose()
    return resultado


try:
    dados = ler_excel(excel, ["DetailItems", "Prefixos"])
except Exception as ex:
    forms.alert("Could not read the Excel file:\n{}\n\n{}\n\n"
                "Shift+click the button to choose another file.".format(excel, ex),
                exitscript=True)

tab_mat = dados["DetailItems"]
tab_pre = dados["Prefixos"]
if not tab_mat or not tab_pre:
    forms.alert("The Excel must have the sheets 'DetailItems' and 'Prefixos'.\n\n{}".format(excel),
                exitscript=True)


# =====================================================================
# 2. Montar biblioteca de materiais e prefixos
# =====================================================================
def cabecalho(tab):
    return [(u"{}".format(h)).strip().upper() if h is not None else "" for h in tab[0]]


def pega(linha, i):
    return linha[i] if i is not None and i < len(linha) else None


def texto(x):
    return "" if x is None else (u"{}".format(x)).strip()


def num(x):
    try:
        v = float(texto(x).replace(",", "."))
        return v if v > 0 else None
    except Exception:
        return None


def indice(cab, nome, aba):
    if nome not in cab:
        forms.alert("Column '{}' not found in sheet '{}'.".format(nome, aba), exitscript=True)
    return cab.index(nome)


cab = cabecalho(tab_mat)
iF, iT = indice(cab, "FAMILY", "DetailItems"), indice(cab, "TYPE", "DetailItems")
iL, iR = indice(cab, "LAMBDA", "DetailItems"), indice(cab, "R_FIXO", "DetailItems")

biblio = {}   # (FAMILIA, TIPO) ou (FAMILIA, "") -> (lambda, R fixo, excluida)
for linha in tab_mat[1:]:
    fam = texto(pega(linha, iF)).upper()
    if not fam:
        continue
    tip = texto(pega(linha, iT)).upper()
    bruto = pega(linha, iL)
    excl = texto(bruto).upper() == "EXCLUDED"
    biblio[(fam, tip)] = (num(bruto), num(pega(linha, iR)), excl)

cabp = cabecalho(tab_pre)
pP = indice(cabp, "PREFIX", "Prefixos")
pU = indice(cabp, "U_MAX", "Prefixos")
pN = indice(cabp, "NORMA", "Prefixos")
pE = cabp.index("ELEMENT") if "ELEMENT" in cabp else None
prefixos = {}  # "ROF" -> (limite, norma, elemento); limite "NA" = sem exigencia
for linha in tab_pre[1:]:
    p = texto(pega(linha, pP)).upper()
    if p:
        bruto = texto(pega(linha, pU)).upper()
        lim = "NA" if bruto in ("N/A", "NA", "-") else num(pega(linha, pU))
        prefixos[p] = (lim, texto(pega(linha, pN)), texto(pega(linha, pE)))


# =====================================================================
# 3. Ler os detail items
# =====================================================================
def param_txt(el, nome):
    p = el.LookupParameter(nome)
    return p.AsString() if p is not None and p.HasValue else None


def espessura_m(inst):
    # DT_Thickness: tenta na instancia, depois no tipo. Revit guarda em pes -> metros
    for el in (inst, inst.Symbol):
        p = el.LookupParameter("DT_Thickness")
        if p is not None and p.HasValue:
            return UnitUtils.ConvertFromInternalUnits(p.AsDouble(), UnitTypeId.Meters)
    return None


def grupo_de(c):
    return c.rsplit(".", 1)[0].strip()


def num_de(c):
    try:
        return int(c.rsplit(".", 1)[1])
    except Exception:
        return 0


elems = (FilteredElementCollector(doc)
         .OfCategory(BuiltInCategory.OST_DetailComponents)
         .WhereElementIsNotElementType()
         .ToElements())

camadas = []
for el in elems:
    if not isinstance(el, FamilyInstance):
        continue
    ul = param_txt(el, "U_Layer")
    if not ul or not ul.strip():
        continue
    ul = ul.strip()
    sym = el.Symbol
    fam = sym.FamilyName.strip().upper()
    tip = (sym.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM).AsString() or "").strip().upper()
    camadas.append({"el": el, "ul": ul, "grupo": grupo_de(ul), "n": num_de(ul),
                    "fam": fam, "tip": tip, "esp": espessura_m(el)})

if not camadas:
    forms.alert("No Detail Items with 'U_Layer' filled in were found in this model.",
                exitscript=True)


# =====================================================================
# 4. Lambda e R de cada camada
# =====================================================================
for c in camadas:
    d = biblio.get((c["fam"], c["tip"])) or biblio.get((c["fam"], ""))
    c["erro"] = None
    if d is None:
        c["erro"], c["lam"], c["r"] = "NOT FOUND", "NOT FOUND", 0.0
        continue
    lam, rfix, excl = d
    if excl:
        c["lam"], c["r"] = "-", 0.0                   # fora do calculo (ISO 6946)
    elif rfix is not None:
        c["lam"], c["r"] = "-", rfix                  # ar / superficie: R fixo
    elif lam is None:
        c["erro"], c["lam"], c["r"] = "NO LAMBDA", "NO LAMBDA", 0.0
    elif not c["esp"]:
        c["erro"], c["lam"], c["r"] = "NO THICKNESS", "NO THICKNESS", 0.0
    else:
        c["lam"], c["r"] = "{:g}".format(lam), c["esp"] / lam


# =====================================================================
# 5. Somar por grupo
# =====================================================================
grupos = {}
for c in camadas:
    g = grupos.setdefault(c["grupo"], {"soma": 0.0, "erros": [], "nums": []})
    g["soma"] += c["r"]
    g["nums"].append(c["n"])
    if c["erro"]:
        g["erros"].append(u"{} {} ({})".format(c["ul"], c["tip"] or c["fam"], c["erro"]))
for nome, g in grupos.items():
    repetidos = sorted(set(n for n in g["nums"] if g["nums"].count(n) > 1))
    if repetidos:
        g["erros"].append(u"U_Layer repetido: " +
                          u", ".join(u"{}.{}".format(nome, n) for n in repetidos))
    prefixo = nome.split(" ")[0].upper()
    if prefixo not in prefixos or prefixos[prefixo][0] is None:
        g["erros"].append(u"prefixo {} nao esta na aba Prefixos".format(prefixo))
        g["limite"], g["norma"], g["elemento"] = None, "", ""
    else:
        g["limite"], g["norma"], g["elemento"] = prefixos[prefixo]


# =====================================================================
# 6. Gravar no Revit
# =====================================================================
VERDE = Color(150, 180, 145)
VERMELHO = Color(180, 110, 110)
LARANJA = Color(205, 180, 110)
CINZA = Color(200, 200, 200)      # sem exigencia de U


def pinta_titulo(v, cor):
    sec = v.GetTableData().GetSectionData(SectionType.Header)
    if sec is None or sec.NumberOfRows == 0:
        return
    lin, col = sec.FirstRowNumber, sec.FirstColumnNumber
    est = sec.GetTableCellStyle(lin, col)
    op = est.GetCellStyleOverrideOptions()
    op.BackgroundColor = True
    est.SetCellStyleOverrideOptions(op)
    est.BackgroundColor = cor
    sec.SetCellStyle(lin, col, est)


relatorio = []
t = Transaction(doc, "Calculate U-Values")
t.Start()
try:
    for c in camadas:
        p = c["el"].LookupParameter("Lambda_DM")
        if p is not None and not p.IsReadOnly:
            p.Set(c["lam"])
        p = c["el"].LookupParameter("R_Layer")
        if p is not None and not p.IsReadOnly:
            p.Set(float(c["r"]))

    for v in FilteredElementCollector(doc).OfClass(ViewSchedule):
        if v.IsTemplate:
            continue
        d = v.Definition
        for i in range(d.GetFilterCount()):
            f = d.GetFilter(i)
            if d.GetField(f.FieldId).GetName() != "U_Layer" or not f.IsStringValue:
                continue
            nome = f.GetStringValue().strip().rstrip(".").strip()   # "ROF 01." -> "ROF 01"
            g = grupos.get(nome)
            if g is None:
                continue
            if g["erros"] or g["soma"] <= 0:
                titulo = u"ERROR - U NOT CALCULATED: " + u"; ".join(g["erros"] or [u"R total = 0"])
                cor = LARANJA
            elif g["limite"] == "NA":
                u = 1.0 / g["soma"]
                titulo = (u"U = 1 / ΣR = 1 / {:.4f} = {:.3f} W/(m²·K)"
                          u"   |   {}: NO U-VALUE REQUIREMENT ({})").format(
                    g["soma"], u, g["norma"], g["elemento"].lower())
                cor = CINZA
            else:
                u = 1.0 / g["soma"]
                ok = u < g["limite"]
                titulo = (u"U = 1 / ΣR = 1 / {:.4f} = {:.3f} W/(m²·K)"
                          u"   |   {} (U < {:.3f}): {}").format(
                    g["soma"], u, g["norma"], g["limite"],
                    "COMPLIANT" if ok else "NOT COMPLIANT")
                cor = VERDE if ok else VERMELHO
            d.ShowGrandTotal = True
            d.ShowGrandTotalTitle = True
            d.GrandTotalTitle = titulo
            try:
                pinta_titulo(v, cor)
            except Exception as ex:
                titulo += u"  [cor falhou: {}]".format(ex)
            relatorio.append((v.Name, titulo))
    t.Commit()
except Exception as ex:
    t.RollBack()
    forms.alert("Something went wrong, nothing was changed:\n\n{}".format(ex), exitscript=True)


# =====================================================================
# 7. Relatorio (janela do pyRevit, no lugar do Watch)
# =====================================================================
camadas.sort(key=lambda c: (c["grupo"], c["n"]))

print("Excel: {}".format(excel))
print("Document: {}\n".format(doc.Title))

output.print_table(
    table_data=[[c["ul"], c["fam"], c["tip"],
                 "-" if c["esp"] is None else round(c["esp"] * 1000, 1),
                 c["lam"], "{:.4f}".format(c["r"])] for c in camadas],
    title="Layers",
    columns=["U_Layer", "Family", "Type", "Thickness (mm)", "Lambda", "R"])

if relatorio:
    output.print_table(table_data=[list(r) for r in relatorio],
                       title="Schedules updated",
                       columns=["Schedule", "Result"])
else:
    print("No schedule with a 'U_Layer' filter was found.")
