"""The parts of a drawing recipe that the bridge's ``apply_drawing_style`` request cannot make: its own linetypes and hatches.

The bridge gives any linetype it does not know the same 6-3 mm dash, and imports .pat files only from the
drawing asset library. Both are done here with one script, so a recipe needs no newer plug-in.
"""
from __future__ import annotations

from pathlib import Path

_SCRIPT = r"""using System;
using System.Collections.Generic;
using System.Linq;
using Rhino;
using Rhino.DocObjects;

public class AlmondDrawingStyle
{
    public static List<Guid> Run(RhinoDoc doc)
    {
        string report;
        try
        {
            // name | layer;layer | dash,gap,...
            foreach (var row in new string[] { @@ROWS@@ })
            {
                var f = row.Split('|');
                var found = doc.Linetypes.FindName(f[0]);
                int index = found != null && string.Equals(found.Name, f[0], StringComparison.OrdinalIgnoreCase) ? found.Index : -1;
                if (index < 0)
                {
                    var made = new Linetype { Name = f[0] };
                    var mm = f[2].Split(',').Select(v => double.Parse(v, System.Globalization.CultureInfo.InvariantCulture)).ToList();
                    for (int i = 0; i < mm.Count; i++) made.AppendSegment(mm[i], i % 2 == 0);
                    index = doc.Linetypes.Add(made);
                    if (index < 0) throw new Exception("Could not create linetype " + f[0]);
                }
                foreach (var path in f[1].Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries))
                {
                    int at = doc.Layers.FindByFullPath(path, -1);
                    if (at < 0) throw new Exception("No layer " + path);
                    doc.Layers[at].LinetypeIndex = index;
                }
            }
            int hatches = 0;
            string pat = @"@@PAT@@";
            if (pat != "")
                foreach (var pattern in HatchPattern.ReadFromFile(pat, true) ?? new HatchPattern[0])
                {
                    if (doc.HatchPatterns.FindName(pattern.Name) == null && doc.HatchPatterns.Add(pattern) < 0)
                        throw new Exception("Could not add hatch pattern " + pattern.Name);
                    hatches++;
                }
            report = "ok|" + hatches;
        }
        catch (Exception ex) { report = "error|" + ex.Message; }   // the layers are fine; do not let the bridge undo
        System.IO.File.WriteAllText(@"@@REPORT@@", report);
        doc.Views.Redraw();
        return new List<Guid>();
    }
}
"""


def _cs(value: object) -> str:
    return str(value).replace('"', '""')


def hatch_path(recipe: dict) -> Path | None:
    """The recipe's .pat file, which must sit beside the recipe."""
    name = recipe.get("hatch_file")
    if not name:
        return None
    if Path(name).name != name or Path(name).suffix.lower() != ".pat":
        raise ValueError(f"hatch_file must be a plain .pat file name, not {name!r}")
    path = Path(recipe["_source_file"]).with_name(name)
    if not path.is_file():
        raise ValueError(f"Hatch file is missing: {name}")
    return path


def bridge_layers(recipe: dict) -> list[dict]:
    """The layers as the bridge should make them: without the linetypes that ``extras_script`` makes, or the
    bridge would create those first with its own dashes."""
    own = recipe.get("linetypes") or {}
    return [{**layer, "linetype": "Continuous"} if layer.get("linetype") in own else layer
            for layer in recipe.get("layers", [])]


def extras_script(recipe: dict, report: str | Path) -> str | None:
    """C# that makes the recipe's linetypes and hatches, or None when it has neither."""
    linetypes, pat = recipe.get("linetypes") or {}, hatch_path(recipe)
    if not linetypes and pat is None:
        return None
    rows = []
    for name, dashes in linetypes.items():
        layers = [layer["path"] for layer in recipe.get("layers", []) if layer.get("linetype") == name]
        rows.append(f"{name}|{';'.join(layers)}|{','.join(f'{float(mm):g}' for mm in dashes)}")
    script = _SCRIPT
    for key, value in {"@@ROWS@@": ", ".join(f'@"{_cs(row)}"' for row in rows),
                       "@@PAT@@": _cs(pat or ""), "@@REPORT@@": _cs(report)}.items():
        script = script.replace(key, value)
    return script
