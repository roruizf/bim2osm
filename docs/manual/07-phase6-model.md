# 07 Phase 6 · Compile, audit and deliver

**Question:** does the compiled model pass the audit, and is it the model to deliver?
**Result:** the client folder `06-model/revisions/rev-<k>/`, numbered in reading order: `01-<p>.osm`,
`02-<p>-verification_report.pdf`, `03-<p>-3d_viewer.html`, `04-<p>-plans.pdf`, `05-<p>-tables.xlsx`,
`06-<p>-weather.epw`, `07-<p>-model_report.pdf` (`<p>` = project name); `verification/` holds `audit.md`, `mapping.csv`, the thermal
register and `manifest.json`.

## The order of the steps

```bash
bim2osm run <project> --from 5        # compile, audit, sheets, verification report, delivery (new revision)
# the agent writes 99-work/agent/report.yaml; the modeller checks it
bim2osm model-report <project>        # 07; refreshes verification/manifest.json
# the modeller: SketchUp; if anything was fixed, handedits --apply and run --from 5 again (below)
bim2osm approve <project> 5 6         # on the modeller's explicit OK
```

A WARN the modeller accepts is declared with its reason (`audit.declared_small`, `ifc_openings.exclude_guid`,
`ifc_shading.declined`) and the check passes; the page lists every declared item with its reason.

## What the modeller checks

1. **EnergyPlus and the audit**: 0 severe errors, 0 geometry warnings; every warning left is explained (in this example five,
   one per stair or lift zone that spans several storeys: EnergyPlus compares the zone's floor area with that of one
   storey; the audit checks that the zone's area is the sum of its spaces). The review page lists the geometry
   audit G1–G11 (G1 runs EnergyPlus for `audit.g1_days` days, default 2); it is approved when no check fails (WARN entries are looked at in the 3D view). With no weather file G1 cannot run: it is FAIL (not run), the model is not approved and phase 6 cannot be closed until `project.json → epw` names one.

![The phase 6 review page: the geometry audit G1–G11, every check with its verdict](img/phase6/review-audit.png)

2. **The model in 3D**: **Open the 3D model** on this review page (or `03-<p>-3d_viewer.html` in the delivered folder; the phase 5 page of the same run has the same button). The page also lists the **delivered files**, what each is for and its size. The viewer shows openings, shading, zones, items to review, what changed since the previous revision. Also in OpenStudio Application or SketchUp.
3. **Each warning and why it is accepted**: the page lists every WARN item of the audit and every exception declared by
   the modeller (small surfaces, IFC openings not placed, IFC shades not covered) with where it lies and why it is accepted.
4. **The model in SketchUp**: the last step before approving (below, Visual check and hand edits).
5. **The model report** (`07`): how the model was made, the simplifications, the areas against the IFC, the envelope's
   thermal properties, the zones. The agent writes `99-work/agent/report.yaml` (the important decisions only), the
   modeller checks it, then `bim2osm model-report <project>`; until then the page lists the `07` as not made yet.

![Model report, summary page](img/phase6/model-report-summary.png)

![Model report: envelope U-values, SHGC and U·A as EnergyPlus computes them](img/phase6/model-report-envelope.png)

## The 3D viewer

One file, no installation, no network: open `03-<p>-3d_viewer.html`.

![The 3D viewer coloured by surface type: an exterior wall selected, its card with the openings, the space, the zone and the IFC wall it comes from](img/phase6/viewer.png)

| To | Do |
|---|---|
| see the inside of a storey | click its name on the left; `0` shows everything again |
| see one thing only | click its row in the legend; the eye hides it |
| know where an element comes from | click it: its card has the IFC class, name, GUID and the share of its area |
| see what changed | colour by **Changes since rev-<k>**; removed elements show as ghosts. It compares geometry, so a renumbered window is not a change |
| check the model | tab **To check**: small surfaces, partial coverage, IFC elements not modelled, and **Could be better** (strips, short walls, narrow rooms, one entry per cause, amber in the scene) |
| say what to change | on a card: Approve, Change, Exclude, a comment; then **Export feedback** and save `feedback-3d.yaml` beside the model, in the same `revisions/rev-<k>/` (or paste it in the chat) |

Marks stay in that browser until they are exported. What is not marked counts as approved. The page says what it does not
have: a delivery from before `mapping.csv` shows no IFC source; the IFC coverage appears after `bim2osm envelope-check` on
that OSM and `bim2osm viewer <project>`.

## Visual check and hand edits

The last step of the phase, listed on the page: open `01-<p>.osm` in SketchUp (OpenStudio plugin) and walk through it.
Fix in the OSM what is faster to fix by hand than to describe (an opening type, a missing piece of window, a shade
that is not needed). A shade has one face and EnergyPlus casts it both ways, so a shade facing the wrong way needs no
fix. Save as `<p>-edited.osm` (or `01-<p>-edited.osm`) in the revision, then:

```bash
bim2osm handedits <project>            # lists every edit (hand-edits.yaml in that revision)
bim2osm handedits <project> --apply    # keeps them: IFC opening types -> overrides, the rest -> patch
bim2osm run <project> --from 5       # recompile: the patch is replayed after the compile
bim2osm model-report <project>
bim2osm approve <project> 5 6      # one compile: both approvals
```

The agent looks for the cause of every edit and fixes the tool or the rule when it can; the patch entry then shows as
"already in the model". In this example every edit was to the shades of the slat screens and the site: 24 panels
reshaped, 71 shades removed (the tree among them) and 23 turned; all kept as a patch, replayed after every compile.

## The model report

`bim2osm model-report <project>`: 16 pages here for a reader who was not there. Numbers come from the OSM, the IFC and the
project files; the important decisions and simplifications come from `99-work/agent/report.yaml`, which the modeller
checks at this approval. The envelope values come from the audit run. Once phase 6 is approved its report is not
rewritten.

## From the model to the IFC and back

`mapping.csv` (also the `mapping` sheet of the Excel) says which IFC element each space, surface, opening and shade of
the OSM comes from, by which rule and how much of its area it explains. Filter by `osm_name` to go to the IFC, by
`ifc_guid` to come back. What has no IFC element says why (an air wall, a boundary drawn in the editor, an interior
floor); nothing is guessed. The names are those of this OSM: after a recompile use the new file. If the rows of the
surfaces say that the IFC inventory is not cached, run `bim2osm envelope-check <project>` once and deliver again.

## Warning signs

- Exterior or ground surfaces of `mapping.csv` without an IFC element: look at them in the 3D view.

- G1 *not run: no weather file*: the model was never simulated; add the site's EPW and run `--from 6` again.
- A warning in the EnergyPlus table marked **NOT EXPLAINED**.
- The model's exterior wall area far from the IFC: check which IFC wall types form the envelope
  (`ifc_envelope_walls` in `report.yaml`).
- Model floor area against the net area of the IFC spaces: the model area is gross (rooms tile the outline), about
  1.1 × net here (7,689 m² against 6,914 m²); a much larger ratio means rooms beyond the outline.
