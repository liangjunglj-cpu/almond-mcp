# Native frame solver

> **Stable since 0.8.0** (the native engine). Its verdicts are design-stage checks, not certification or
> code compliance. The Karamba route (`engine="karamba"`, shells) is still **(BETA)**, under test.
> Status per feature: [simulation-stable-readiness.md](simulation-stable-readiness.md).

`validate_structure` analyses line models (beams, columns, trusses, frames) with
Almond's own 3D frame solver by default. Users no longer need Karamba3D for these;
Karamba remains available for shells and as a cross-check.

| | Native (`engine="auto"` / `"native"`) | Karamba (`engine="karamba"`) |
| --- | --- | --- |
| Install | nothing beyond almond-mcp + almondbridge | Karamba3D 3.1 licence (trial: 20 members) |
| Elements | straight beams (axial, torsion, biaxial bending), truss bars | beams, shells |
| Solve time, 20-member frame | ~13 ms (+ ~160 ms model export) | ~1.5 s |
| `visualize_structure` round trip | ~0.4–0.6 s (export, solve, draw) | ~1.2 s |
| `analysis_method` | `"native"` | `"api"` / `"template"` / `"rule_based"` |

![Rhino 8 with the native overlay and no Karamba assemblies loaded](images/native-solver/rhino-native-no-karamba.jpg)

*Rhino 8 with Grasshopper/Karamba never loaded (command line: "Karamba assemblies
loaded: 0"); the Atelier-07 mezzanine frame solved by the native engine and drawn by
the bridge's overlay.*

## Design codes

Combination factors, material factors and the deflection limit come from a design code profile:
the built-in Eurocode recommended values by default, a National Annex file you add, or `off`
(unfactored). See [design-codes.md](design-codes.md).

## In the Almond panel

The same engine runs from the panel, with no AI client: run **AlmondStructure**,
keep the engine on **Almond native**, select the members and **Use Rhino
selection**. Step 02 adds the native options (floor imposed and build-up loads,
loads from placed models, connections, load combinations, stability, deflection
span, and the viewport overlay: deflected shape or first buckling mode).
**Run native analysis** exports the conditioned line model, runs
`almond-mcp solve` out of process (JSON in, JSON out: `almond_mcp/structure_study.py`),
draws the result through the same `structure_draw` overlay the MCP tools use,
and fills step 04 with deflection, utilization, the governing combination,
αcr and the load facts. **Clear viewport overlay** removes the drawing.

![Panel, rigid joints: 219.1x8 under the residential floor load passes](images/native-solver/panel-rigid.jpg)
![Panel, simple connections: the same section fails on deflection](images/native-solver/panel-simple.jpg)
![Panel, first buckling mode of the resized frame](images/native-solver/panel-buckling.jpg)

**Open full results ↗** (or the `AlmondResults` command) opens the **Almond Results** panel,
docked beside the Almond panel: a summary, then every member (role, section, length, ULS
utilization with its governing check and combination, design forces N/V/M/T, stress, slenderness
and χ, SLS deflection and span/deflection, end connections), the support reactions for each
combination, the combinations and stability, the loads and settings, and all notes. Click a member
to select it in Rhino; **Save CSV** writes the member table. The same tables are available to the
MCP tools with `validate_structure(..., detail=True)`.

![Almond Results panel](images/native-solver/results-panel.jpg)

The panel and `visualize_structure` give identical numbers (both call
`native_structure` and share `structure_study.draw_message`): on the A07
mezzanine 219.1x8 rigid 18.46 mm / 85.6 %, simple 25.93 mm (limit 24.8) /
97.8 %, 244.5x10 simple 15.67 mm / 65.8 %, αcr 126.08.

The plugin finds the solver as `uvx almond-mcp@<plugin version> solve` (a
development build without a release version takes the latest), or the
command line in `ALMOND_SOLVER_COMMAND`. A protocol number in every request
and reply catches a plugin/solver mismatch.

## Live view

`visualize_structure` uses the same engines: the server exports the model
(`structure_model`), solves it with `frame_solver`, and sends the solved field to the
bridge (`structure_draw`), which draws it with the same overlay as the Karamba route —
deformed shape coloured by displacement or utilization, supports, loads and a
PASS/FAIL legend. The PASS/FAIL is `validate`'s (`view_result` returns the same
checks as `verdict`; the draw message carries `verdict_status`, and the server
replaces the status of an older bridge, which judged the absolute displacement and
ignored Class 4). The legend's headline is the member deflection, with the absolute
displacement (which scales the drawing) and the storey drift below it. Display-only updates (`reanalyze=False`: scale, colouring, reveal,
physics on/off, `display_guids`) resend no geometry.

![Karamba and the native engine on the same frame](images/native-solver/native-vs-karamba.jpg)

![Sizing loop on the native engine](images/native-solver/iteration.jpg)

![Section A-A, one frame line drawn, all members solved](images/native-solver/section.jpg)

Stills: `examples/almond_promo/native_doc_capture.py` (drives the real tool code
against Rhino) and `native_doc_compose.py`.

`engine="auto"` routes to Karamba when the structure type is shell, gridshell or
membrane, when the selection contains shells, or when the installed bridge cannot
export a structural model (older than this change); the result then carries a
warning saying why.

## Method

- Direct stiffness method, Euler-Bernoulli beams, 6 DOF per node, rigid joints
  (`almond_mcp/frame_solver.py`, numpy only, written from the textbook method).
- Uniform and linearly varying member loads (self weight, floor-load triangles and
  trapezoids) are exact within each member: consistent fixed-end forces, Hermite
  interpolation of the end displacements plus the fixed-fixed particular solution
  `v = x²(L−x)²[w_a(3L−x) + w_b(x+2L)] / 120EIL`, so one element per member gives the
  exact deflected shape and moment diagram.
- Linear elastic, static; first order, with a second-order (P-Δ) analysis when the
  stability check calls for it (see Stability). Singular systems are reported as a
  **mechanism** with the nodes involved, never solved silently.
- Rotations at nodes that only truss bars meet are restrained automatically and
  reported (they carry no load).

## Modelling conventions (same as the Karamba path)

The bridge's `structure_model` message exports the conditioned geometry used by the
Karamba path: welded nodes, members split at intersections, inferred sections, curved
axes polygonized identically. `almond_mcp/native_structure.py` then applies:

- **Supports:** declared Rhino points (snapped to the nearest node within 50 mm), else
  every lowest-Z node. `fixed_supports=False` pins them (translations only).
- **Sections** from each member's spec (meters): CHS (`diameter`, `wall`), box/RHS (`height`,
  `width`, `wall`), solid rectangle (`height`, `width`), and doubly symmetric I-sections
  (`shape` "i", `height`, `width`, `web`, `flange`; no root radii, warping constant
  I_w = t_f b³ (h − t_f)²/24). The Rhino bridge exports hollow and solid sections; I-sections
  come from model JSON.
- **Curved members:** the bridge polylines curves to the document tolerance (1 mm), often
  dozens of vertices per piece. Each smooth run is analysed as equal chords within 1/500 of
  its length of the curve, turning at most 0.1 rad each, at most 24 per piece
  (`CURVE_SAGITTA_RATIO`, `MAX_CURVE_TURN`, `MAX_CURVE_SEGMENTS`; `curve_ratio=None` keeps
  every vertex). The chords of one run are one member for the EN 1993 checks, with their
  moments read in the member's chord axes (each chord's own turned axes would put false kinks
  into the moment diagram). The real N·e bending of a curved member makes its diagram
  non-linear; Table B.3 reads it as transverse load on the member (a pure N·e member takes
  about 0.95 from the uniform-load row, see the C_m notes below). A 336-piece
  diagrid vault exported with 15,456 vertices solves at 1,197 nodes; on a smaller vault the
  results stay within 0.1 % of a 16-chords-per-piece reference.
- **Size:** the dense solver works within a fixed 6 GB budget (`DENSE_BUDGET_GB`; measured
  peaks: assembly 6 n², α_cr 10 n² doubles, so at most 11,180 DOF first-order and 8,660 DOF
  with the stability check). The verdict never depends on what else is open: low free memory
  only adds a warning. Before anything is assembled, the worst case (every bending member
  compressed and refined) is estimated; over budget, curved members are coarsened (8, 4, 2
  chords per piece), then the stability refinement drops to 3 or 2 elements per member (with
  a warning). Only a model that still does not fit returns `status: "error"` ("Model too
  large for the dense solver: N nodes ... X GB") with `results.model_size`, never a
  `MemoryError`.
- **Loads:** `load_kn` shared equally by the free joints (where members meet or end; the
  vertices along a curve are not joints), acting downward; a curve only between supports
  (a lone arch) carries it as a uniform line load. Self weight γ·A along every member
  unless `self_weight=False`.
- **Deflection limit:** span/250. For beam/frame every member is checked against its own
  span: the drawn member (one curve or line, however it was split at joints, plus pieces
  carrying on in line) between the points that support it, twice the overhang for a
  cantilever. The governing member (largest deflection/limit) is named in the verdict and
  in `results.governing_deflection`; `max_deflection_mm` and `deflection_limit_mm` are
  its values, `largest_deflection_mm` the largest of any member. A frame working as a
  surface (no straight columns, not taller than wide, at least half its member length curved
  or inclined: vaults, gridshells, arches) is checked twice instead: **global**, the largest
  node displacement against the structure's span (twice the largest plan distance from a
  node to its nearest support: a vault's crown gives the distance between its springings),
  and **local**, each member's sag between its own joints against its length.
  `governing_deflection.kind` says which governs (`member`, `global`, `local`);
  `results.surface_deflection` has both. Other structure types use the overall extent;
  `span_m` overrides any of these. A column held at two or more points is measured floor to floor
  (below), so its span is the storey height; a column held only at its base (a free-standing
  post) still gets the cantilever rule (twice its height).
- **Deflection measured** per member relative to what holds it (`member_deflections`):
  beams from their supports (cantilevers from the root, root rotation included);
  steep members (columns, braces, diagrid bars, ≥ ~45°) held at two or more points
  — supports, a brace or column below, or a floor that reaches another member's
  support path — from the chord through those points' displaced positions, so a
  storey's sway is not column deflection. Pieces that kink by less than ~1.8° form
  one member: the columns of a 60°-twisted tower are one helical member from the
  foundation to the roof, measured floor to floor. A lone post (its arm is not a
  floor) stays a cantilever.
- **Storey drift** (`storey_drift`): per steep member line on a support path, the
  horizontal displacement between consecutive held points over their height, at
  SLS characteristic, against h / `storey_drift_limit_ratio` (300, a project default
  in the profile: no Eurocode clause fixes it). Per storey in `results.storey_drift`;
  it fails the check and names itself in the verdict when it governs (not judged for
  `structure_type="truss"`).
- **Member checks (EN 1993-1-1, `almond_mcp/ec3.py`), per member** (the member between its
  joints, whatever the analysis split it into), for every ULS combination:
  - **Section class** from Table 5.2 for the actual stresses, with ε = √(235/f_y):
    CHS d/t against 50/70/90 ε² (Class 4 above 59.6 in S355); RHS walls (c = h − 3t) and
    I-section webs from ψ and α; I-section flange outstands 9/10/14 ε. **Class 4 fails as
    not covered** (effective sections, EN 1993-1-5/-1-6, are not applied).
  - **Cross-section** 6.2.1(7) `|N|/N_Rd + |M_y|/M_y,Rd + |M_z|/M_z,Rd` (CHS: resultant
    moment), elastic moduli by default; plastic only for Class 1/2 when plastic design is
    requested.
  - **Flexural buckling** 6.3.1 about both axes with L_cr = the member length, curves from
    Table 6.2: hollow sections **cold-formed (EN 10219) → curve c by default**, hot-finished
    (EN 10210) → a (a0 for S460) with `fabrication="hot_finished"`; rolled I by h/b and t_f.
  - **Lateral-torsional buckling** 6.3.2.1–6.3.2.2 for steel I-sections:
    M_b,Rd = χ_LT W_y f_y/γ_M1 (W_pl,y for Class 1/2 with plastic design, else W_el,y), χ_LT by
    the **general case 6.3.2.2** with the Table 6.4 curves (I-sections treated as rolled, as for
    Table 6.2: a for h/b ≤ 2, b above). **M_cr is computed numerically** (`almond_mcp/ltb.py`):
    an eigen analysis of each segment between lateral restraints with thin-walled beam elements
    (lateral displacement, its slope, twist and warping per node) under the segment's own ULS
    moment diagram, member loads and nodal loads, **gravity loads on the top flange** (z_g = +h/2,
    destabilising; members steeper than 45° take loads at the shear centre). Segments: the
    members between joints, with pieces of one straight beam that meet nothing else merged (a
    polyline beam with an intermediate point stays one segment); ends are forks (v = φ = 0,
    lateral bending and warping free) where a support or another member is, a cantilever is
    held at its root (v = v′ = φ = 0) and free at its tip. Hollow sections are not susceptible.
    `lateral_restraint="continuous"` (a deck, slab or bracing holds the compression flange)
    skips the check. Reported per member: `ltb_utilization`, `m_cr_knm`, `lambda_lt`, `chi_lt`,
    `ltb_curve`, `cm_lt`, `ltb_length_m`, `ltb_ends`. The λ̄_LT,0 = 0.4 "ignore" rule of
    6.3.2.2(4) (a Nationally Determined Parameter of 6.3.2.3) is not used: the curve's own 0.2
    plateau applies.
  - **Compression + bending** 6.3.3 (6.61)/(6.62) with the **Annex B** interaction factors
    (Class 3 form with elastic moduli, Class 1/2 form with plastic) and Table B.3 C_m read
    from each member's own moment diagram: the end moments M_h and ψM_h, the mid-span moment
    M_s, and the transverse load on the member taken from the change of slope between its
    stations (none → row 1, 0.6 + 0.4ψ; spread evenly → the uniform-load column; one or two
    point loads standing out → the concentrated-load column; anything mixed → the uniform
    column, which is never lower). Rows 2 (α_s = M_s/M_h) and 3 (α_h = M_h/M_s) meet row 1 as
    the load goes to zero, so C_m has no cliff. C_m ≥ 0.4. A member with a free end (a
    cantilever) buckles in a sway mode: C_m = 0.9 (Table B.3 note); frame sway is in the
    global second-order analysis, so other members take the non-sway rows. Diagrams the
    table does not draw (a concentrated moment inside the member, a peak away from both the
    ends and mid-span) take its upper bound 1.0. The member results report the case used
    (`cm_y_basis`, `cm_z_basis`).
    Table B.1 for members not susceptible to torsional deformation;
    **Table B.2** (k_zy with C_mLT, M_y,Rk × χ_LT) for unrestrained I-sections.
  - **Shear** 6.2.6: V_pl,Rd = A_v (f_y/√3)/γ_M0 along both local axes (CHS: the
    resultant), with the 6.2.6(3) shear areas: I/H (no root radii) A − 2bt_f + t_w t_f ≥
    η h_w t_w parallel to the web, A − h_w t_w parallel to the flanges; RHS A·h/(b + h) and
    A·b/(b + h); CHS 2A/π; solid bars A. η = 1.0, the 6.2.6(3) Note's conservative value (the
    recommended 1.2 of EN 1993-1-5 is a Nationally Determined Parameter and is not applied).
    Reported per member as `shear_utilization`, `v_pl_rd_kn` [y, z] and `shear_rho`.
  - **Shear buckling flag** 6.2.6(6): webs (RHS walls) with h_w/t_w > 72ε/η need
    EN 1993-1-5 and **fail as not covered**, like Class 4 (`shear_buckling: true`).
  - **Bending with high shear** 6.2.8: where V_Ed > 0.5 V_pl,Rd at a station, ρ =
    (2V_Ed/V_pl,Rd − 1)² and the bending resistance there uses (1 − ρ)f_y on the shear area:
    eq. (6.30) W_pl,y − ρA_w²/(4t_w) for I-sections about the major axis (elastic moduli:
    W_el,y − ρ t_w h_w³/(6h)); every other case reduces the whole modulus (safe side).
    The buckling checks (6.3.3) keep the unreduced resistances.
  - γ_M0, γ_M1 from the design code profile.

**Not covered:** shells, large-displacement (geometrically nonlinear) analysis beyond P-Δ, torsion, shear buckling resistance (EN 1993-1-5; flagged, see above), Class 4 effective sections, aluminium to EN 1999, dynamics, connections. Results are a preliminary design check, not an engineer's sign-off.

### Validation

- `tests/test_hand_calculations.py` and `tests/test_ec3.py`: closed forms worked from first
  principles and from the standard's text (beam, cantilever, column buckling on curves a and
  c, Table 5.2 classes by grade, every Table B.3 C_m sub-case, one solved member per Table
  B.3 row (end moments, UDL with fixed ends, mid-span point load, cantilever, curved member),
  an Annex B case where k = 1.3, shear areas and
  V_pl,Rd per section type, ρ and eq. (6.30), the h_w/t_w flag, Table 5.1 bow amplitudes, the
  5.3.2(6) condition, a bowed propped column against the closed-form second-order solution, the
  5.3.2(3)b column count; M_cr exact for uniform moment, the 4.013 cantilever, C1 = 1.13 / 1.365
  and the ECCS load-height formula, χ_LT and M_b,Rd end to end, Table B.2 k_zy).
- `tools/mutation_check.py` plants known engineering errors one at a time (wrong factors,
  wrong curve, unscaled class limits, buckling length of one analysis element, ...) and
  reports whether the tests catch each. 2026-12-17: all 74 caught. Eleven were new (geometric stiffness,
  second order, environment engine); three of those got past the tests at first and now have their own:
  torsional buckling, axial forces that settle in the second-order analysis, the lowest α_cr of several
  combinations.
- Before October 2026 the member check combined compression and bending with k = 1 (up to
  ~15 % unconservative against Annex B), used curve a for every hollow section (cold-formed
  sections ~23 % unconservative at λ̄ = 1), did not scale class limits by f_y, and — with the
  stability check on — buckled members over one quarter of their length (the stability
  check's subdivision). All four are fixed and covered by tests.

## Stability (EN 1993-1-1 5.2)

With `stability="auto"` (the default), every ULS combination gets:

- **Elastic critical load factor α_cr**: the smallest α with det(K + α·K_G) = 0, where K_G is
  the consistent geometric stiffness from the first-order axial forces (compression softens,
  tension stiffens; Wagner term in torsion). Solved as a symmetric eigenproblem through the
  Cholesky factor of K. Compression members are split into 4 elements first — one element
  per member overstates α_cr by ~22 % for a pin-ended column; four are within ~0.05 %. Between stiff joints
  (a brace in a gridshell) the error is larger: +1.3 % with two, +2.2 % with three, +0.75 % with four, always from
  above (`tests/test_gridshell_buckling.py`, against mesh-free stability functions).
  **Open sections:** there is no warping term in the torsional stiffness, so an I-section frame (model JSON
  only; the bridge exports none) can show a torsional mode that is too low: 11.2 against 16.4 in OpenSees on the
  benchmark frame. It errs on the safe side and can trigger the second-order route or a false instability.
- **Sway imperfections** (5.3.2): φ = φ₀·α_h·α_m with φ₀ = 1/200, α_h = 2/√h (⅔…1),
  α_m = √(0.5(1 + 1/m)), h the height of the structure, applied as horizontal forces φ·V at
  every loaded node in +x, −x, +y and −y; the member checks take the worst direction. No
  columns (no height) → no sway imperfection.
  **m per sway direction (5.3.2(3)b):** the columns in a row, i.e. the column lines standing in
  one vertical plane parallel to the sway (lines within 50 mm across it), counting only those
  that carry N_Ed ≥ 50 % of that row's average column load under the ULS combination (a line's
  load is its largest compression). With several rows the smallest m governs (largest α_m, on
  the safe side for every row). The report gives `phi_x`/`m_x` and `phi_y`/`m_y` per
  combination (`sway_imperfections`) and the largest under `sway_imperfection`.
- **Local bow imperfections** (5.3.2(6)–(7)), in the second-order analysis (α_cr < 10) only:
  e0 from **Table 5.1, elastic analysis** (a0 L/350, a L/300, b L/250, c L/200, d L/150) with
  the member's Table 6.2 curve about each axis, applied as the **equivalent loads of
  Figure 5.4**: a uniform 8N_Ed·e0/L² along the member and 4N_Ed·e0/L against it at each end
  (self-equilibrating), bulging the way the frame sways in each ±x/±y variant. A compressed
  steel member gets a bow about an axis only when 5.3.2(6) asks for it: at least one
  moment-resistant end (its own end not released about that axis, at a rotationally
  restrained support or a joint with another unreleased bending member) **and** λ̄ >
  0.5·√(A·f_y/N_Ed), λ̄ in-plane for the member hinged at its ends (i.e. N_Ed > N_cr/4).
  Skipped otherwise, with the reason counted per member axis in
  `stability.bow_imperfection.skipped`: "alpha_cr >= 10" (the clause covers frames sensitive
  to second-order effects only), "no moment-resistant end" (pin-ended members and truss bars:
  their bow is covered by the 6.3 member check), "lambda_bar <= 0.5 sqrt(A fy / N_Ed)", "not
  steel". Applied bows are listed in `stability.bow_imperfection.applied` (member, axis,
  curve, e0, N_Ed, λ̄ and its limit). The 6.3 member checks still run on these members
  (5.2.2(3)b), which is conservative.
- **Regime** (5.2.1): α_cr ≥ 10 → first-order results; 1 < α_cr < 10 → a second-order
  (P-Δ) ULS analysis, iterating (K + K_G(N))·u = F until the axial forces settle; α_cr ≤ 1
  (or a second-order stiffness that stops being positive definite) → **FAIL, unstable**.
- Member buckling checks use L_cr = the member length, also when the stability check has
  split the member into elements: conservative for non-sway frames (α_cr ≥ 10) and permitted
  after a global second-order analysis with sway imperfections (5.2.2(7)b).
- Extra member loads (the bows) are solved exactly like case loads: equivalent nodal loads
  through the same static condensation, and the member's own load in the internal force
  recovery (`member_loads` on `solve_linear` / `solve_second_order`).

`visualize_structure(view="buckling")` draws the first buckling mode of the governing ULS
combination with its α_cr and a STABLE / SWAY-SENSITIVE / UNSTABLE badge.
`stability="off"` returns to first-order without imperfections.

Verified against closed forms: pin-ended Euler column (one element: exactly 12/π² × the
Euler load, the textbook value; eight: within 0.003 %), cantilever (2L effective length),
sway of a fixed-base portal with a stiff beam (π²EI/L² per column, within 0.04 %), and the
exact second-order cantilever deflection H/(Pk)·(tan kL − kL) and base moment (within
1e-5).

![Buckling modes](images/native-solver/stability.jpg)

Live, Atelier-07 mezzanine (2026-10-01), simple connections, floor 2.0 Q + 1.0 G kN/m²:
held by the concrete walls, the CHS 244.5×10 frame is STABLE (α_cr = 126, first-order). The
same frame in slender CHS 114.3×4 is sway-sensitive (α_cr = 5.97): the pin-ended mid column
buckles first, and the ULS check switches to second-order (3 iterations).

## Connections (end releases)

`connections="rigid"` (default) makes every joint transmit moment. Real bolted steel and
timber framing is usually closer to **simple construction**, and rigid joints flatter
beam deflection, so `connections="simple"` models it:

- **Beams** (members within ~3° of horizontal) are pinned for major-axis bending where they
  *stop* — not where another member carries on in line, so pieces drawn along one line
  form one continuous member and secondary beams pin into continuous primaries and walls.
  Minor-axis (plan) rotation stays continuous, which is what stops pin-ended columns
  spinning about their own axis.
- **Braces** (inclined members) are pinned in both bending axes; **columns** stay continuous.
- Torsion is released at one end of any member pinned at both ends, so it cannot twist as
  a rigid body.
- **Per member:** a curve's user text `almond:release` = `pinned` | `pinned_start` |
  `pinned_end` | `rigid` overrides either mode (the bridge exports the curve's own start and
  end so one-sided releases know the direction). Two more words ignore the orientation rule:
  `bar` releases both bending axes at both ends (a pin-jointed truss bar, checked as a
  compression member over its own length) and `hinged` releases major-axis bending only at
  both ends (a planar truss member or simple beam that stays continuous in plan).

**Sections per curve.** A curve's user text `almond:section` sets its section, in millimetres unless a
unit follows (`rect 30x64 cm`):
`rect 300x640` (solid, width x depth: concrete, timber), `box 200x300x8` (width x depth x wall) or
`chs 114.3x4` (diameter x wall). It takes precedence over a section inferred from the geometry; the
panel's *Override beam section* still overrides everything. An unreadable value is reported as a
warning and the inferred or default CHS is used.

The solver applies releases by **static condensation**: the released end DOFs are
eliminated from the member's stiffness and fixed-end forces, then recovered after the solve
so deflected shapes and moment diagrams stay exact (a member pinned at both ends between
fixed supports reproduces 5wL⁴/384EI with zero end moments). Releases can leave rotations
that nothing stiffens, or let pieces of a member twist as a group with no load acting on
them; those zero-energy, rotation-only modes are pinned out and reported. A mode that moves
a translation or carries load is a real mechanism and is reported as one (for example a chain
of pin-ended pieces with nothing under the shared node). The overlay draws pinned ends as
small circles.

![Rigid vs simple connections](images/native-solver/connections.jpg)

Live, Atelier-07 mezzanine (2026-10-01), floor 2.0 Q + 1.0 G kN/m², EN 1990: with rigid
joints CHS 219.1×8 passes (18.5 mm, u 0.86); with simple connections (14 pinned ends) it
fails (25.9 mm > 24.8 mm, u 0.98); the next size tried, CHS 244.5×10, passes (15.7 mm,
u 0.66).

## Explicit loads in the model

The conditioned model may carry its own loads in `model["loads"]`, each with a case G or Q:
nodal forces and moments at a point (`{"point_m": [x, y, z], "force_kn": [fx, fy, fz], "case": "Q"}`,
snapped to the nearest node within 50 mm) and line loads along a model member
(`{"member": i, "w_start_kn_m": [...], "w_end_kn_m": [...], "case": "G"}`, uniform when `w_end` is
omitted, otherwise varying linearly along the member and split exactly over its pieces). The
structural reference library uses this to analyse its benchmark loads; the Rhino bridge does not
export loads yet, so for drawn geometry the loads remain `load_kn`, the floor loads and the placed
assets. Supports may be `lateral-x` / `lateral-y` as well as the types above: a horizontal restraint
only, the out-of-plane bracing a planar truss or frame relies on.

## Structural reference library

`list_structural_references`, `get_structural_reference`, `analyze_structural_reference` and
`place_structural_reference` expose twelve benchmarked typologies (the models of
`benchmarks/` and `tests/test_structural_typologies.py`) as parametric line models:
analysed here with their benchmark loads and compared with the textbook closed form, or
drawn in Rhino with `almond:section`, `almond:release`, `almond:load` and `almond:support` user text for
`validate_structure`. See [StructuralReferences/README.md](../StructuralReferences/README.md).

## Load combinations (EN 1990)

Every load carries a case: **G** (permanent — self weight, `floor_dead_kn_m2`, the weight
of placed items) or **Q** (variable — `load_kn`, `floor_load_kn_m2`, contents and
occupants of placed items). The solver factorises the stiffness matrix once, solves each
case, and builds every combination by exact superposition (displacements, member forces
and member load shapes), so a combination costs no extra solve.

With `design_basis="en1990"` (the default):

| Check | Combination | Factors |
| --- | --- | --- |
| Deflection (L/250) | SLS characteristic | 1.0 G + 1.0 Q |
| Member utilization | ULS 6.10 (default) | 1.35 G + 1.5 Q |
| Member utilization | ULS 6.10a / 6.10b (`uls_combination="6.10ab"`), worse per member | 1.35 G + 1.05 Q / 1.15 G + 1.5 Q |

Recommended values of EN 1990 Table A1.2(B) (γ_G 1.35, γ_Q 1.5, ψ0 0.7 for category A,
ξ 0.85); national annexes may differ. Results report the governing combination per member,
every combination's maxima and reactions, and the overlay draws the SLS shape coloured by
the ULS envelope. `design_basis="unfactored"` checks both at G + Q, which is the Karamba
route's basis.

![EN 1990 combinations](images/native-solver/load-combinations.jpg)

Live, Atelier-07 mezzanine (2026-10-01), floor 2.0 kN/m² (Q) + 1.0 kN/m² (G): CHS 193.7×8
looked adequate for strength unfactored (u 0.76) but fails at ULS (u 1.10; 1.04 with
6.10a/b) as well as on deflection (26.8 mm > 24.8 mm). CHS 219.1×8 passes both (18.5 mm,
ULS u 0.86 — up from 0.59 unfactored).

## Floor area loads

`validate_structure(..., floor_load_kn_m2=2.0, floor_dead_kn_m2=1.0)` (and the same on
`visualize_structure`) loads every floor bay of the frame:

- **Bays** are the areas enclosed by beams on one level (faces of the plan graph, found
  with a half-edge walk). A straight line between two adjacent supports with no beam
  along it is a **bearing wall**: bays close on it and its share goes straight into those
  supports (in the reactions, bending no member). Diagonals between supports that would
  cut an already closed bay are rejected.
- **Distribution:** rectangular bays use 45° lines from the corners — short edges carry a
  triangle, long edges a trapezoid. Above 2:1 the bay spans one way onto its long edges
  (q·s/2 along the middle l − s) with the 45° rule still applied at the short ends: each
  short beam carries its triangular end strip (q·s²/4), so the bay's load q·s·l is conserved
  and short beams are never left unloaded. Such bays are counted as `one_way_bays` per level.
  Other convex bays use a centroid fan (each edge a triangle peaking under the centroid).
- **Exact:** members are split at the load shape's kinks and each part carries a linear
  load, solved exactly (a triangle on a simple span reproduces `WL³/60EI` and `WL/6`).
- **Loads:** `floor_load_kn_m2` is the imposed (occupancy) load — e.g. 1.5–2.0 kN/m² for
  homes (EN 1991-1-1 category A) — and `floor_dead_kn_m2` the superimposed dead load
  (build-up, finishes). Set `load_kn=0` so the generic node load does not double count.

![Floor area loads on the mezzanine](images/native-solver/floor-loads.jpg)

Live, Atelier-07 mezzanine (2026-10-01): 8 bays, 62 m², 4 bearing-wall edges on the
east wall; 2.0 + 1.0 kN/m² gives 186 kN (18.75 kN straight into the wall), reactions
192.2 kN with self weight. CHS 193.7×8 — which passed the earlier simplified 150 kN node
load — now fails at 26.8 mm against L/250 = 24.8 mm; the lightest passing tube is
CHS 219.1×8 (18.5 mm, utilization 0.59).

## Loads from placed assets

`validate_structure(..., asset_loads=True)` and `visualize_structure(..., asset_loads=True)`
add the gravity load of every placed library asset that stands on (or hangs from) the
frame:

- **Load data:** `GeneratedAssetfiles/structural-loads.json` gives each of the 50 library
  assets an estimated self weight (dead) and in-use load (imposed: occupants at 80 kg,
  water in a filled bath, books on shelves), with category defaults for other libraries.
  These are typical-product estimates, not measured or manufacturer data. The entry is
  also returned by `get_generated_asset_passport` as `structural_loads`.
- **Placements:** Rhino objects tagged with an Almond asset id (`Almond.AssetId`,
  `almond:asset_id`) via the bridge's `asset_placements` message, or the scene ledger
  when `scene_id` is given.
- **Load path:** floor items load the highest frame level up to 1.6 m below their base (a
  lamp on a desk still loads the floor); ceiling items hang from the lowest level up to
  1.5 m above their top. The load goes to the nearest member, or is shared by the lever
  rule between the two parallel members either side (a floor spanning one way between
  them). Members are split at the load points, so point loads are exact.
- **Not applied, and reported why:** wall-mounted items, ground-only items (trees, cars,
  street furniture), structural elements, assets outside the frame's plan, and assets
  with no frame level below.
- **Sizes:** the load is the nominal product's. A placement whose plan size differs from
  the catalogue product by more than 1.5× (or less than 0.67×) is flagged, not rescaled:
  Almond's placement scale usually corrects generated-mesh proportions.

**Asset loads and floor loads.** A code imposed floor load (`floor_load_kn_m2`, e.g.
EN 1991-1-1 category A, 1.5–2.0 kN/m²) already covers movable furniture and people. Use
asset loads to check heavy, specific items (a filled bath, full bookshelves, a kitchen
island) on top of the floor load — accepting some double counting as conservative — or
on their own with the superimposed dead load as a furniture check.

![Placed furniture as loads](images/native-solver/asset-loads.jpg)

Live, Atelier-07 mezzanine (2026-10-01): 7 placed assets on the frame — bathtub
(45 kg + 260 kg water and bather), bed (90 + 160 kg), toilet, a throw and three pendants
hung beneath — total 6.6 kN; 15 placements reported as skipped (ground floor, study wing).
CHS 114.3×4 under furniture and self weight only: 17.2 mm, utilization 0.30.

## Benchmarks

Asserted in `tests/test_frame_solver.py` (20 closed-form cases including equilibrium,
superposition, orientation invariance, mechanisms, section properties and EN 1993
buckling) and `tests/test_native_structure.py` (Karamba cross-check). Regenerate the
tables with `uv run python tools/run_structural_benchmarks.py`.

### Closed form (CHS 114.3×4, S235)

| Case | Closed form | Exact (mm) | Native (mm) | Error |
| --- | --- | ---: | ---: | ---: |
| Cantilever, tip load 10 kN, 3 m | PL³/3EI | 203.0514 | 203.0514 | 0.0e+00 |
| Cantilever, UDL 5 kN/m, 4 m (1 element) | wL⁴/8EI | 360.9803 | 360.9803 | 1.1e-16 |
| Simply supported, UDL 8 kN/m, 6 m | 5wL⁴/384EI | 304.5771 | 304.5771 | 6.7e-16 |
| Simply supported, midspan 12 kN, 5 m | PL³/48EI | 70.5040 | 70.5040 | 7.8e-16 |
| Fixed-fixed, UDL 6 kN/m, 5 m | wL⁴/384EI | 22.0325 | 22.0325 | 1.1e-16 |
| Two-bar truss, apex 20 kN | PL/2EA·sin²α | 0.2386 | 0.2386 | 2.2e-16 |

### Karamba3D cross-check

Reference runs: Karamba3D 3.1 (karambaCommon 3.1.60921) in Rhino 8, 2026-09-30, on the
same geometry and conventions (`tests/data/karamba_reference.json`).

| Model | Section | Load (kN) | Karamba δ (mm) | Native δ (mm) | Δ | Karamba u | Native u | Δ |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| portal_cantilever | CHS 114.3×4 | 10 | 110.45 | 110.15 | -0.3% | 1.209 | 1.209 | +0.0% |
| mezzanine | CHS 114.3×4 | 150 | 183.01 | 182.32 | -0.4% | 3.588 | 3.501 | -2.4% |
| mezzanine | CHS 139.7×5 | 150 | 82.05 | 81.59 | -0.6% | 1.910 | 1.911 | +0.1% |
| mezzanine | CHS 168.3×6.3 | 150 | 38.56 | 38.25 | -0.8% | 1.072 | 1.076 | +0.4% |
| mezzanine | CHS 193.7×8 | 150 | 20.92 | 20.71 | -1.0% | 0.664 | 0.668 | +0.5% |
| mezzanine | CHS 219.1×8 | 150 | 14.52 | 14.33 | -1.3% | 0.519 | 0.522 | +0.5% |
| mezzanine | CHS 114.3×4 | 0.001 | 6.20 | 6.19 | -0.2% | 0.106 | 0.107 | +0.7% |
| mezzanine | CHS 114.3×4 | 50 | 65.11 | 64.87 | -0.4% | 1.235 | 1.238 | +0.3% |
| mezzanine | CHS 114.3×4 | 100 | 124.06 | 123.59 | -0.4% | 2.375 | 2.370 | -0.2% |

The deflection gap grows slightly with stockier sections: Karamba uses Timoshenko
beams (shear deformation), the native solver Euler-Bernoulli. Bending-governed members
match Karamba's utilization within 1 %; compression members can differ by up to ~11 %
(EN 1993 6.3 linear interaction here, Karamba's own interaction factors there).

Live check (2026-10-01): the mezzanine exported from Rhino through `structure_model`
gave native 182.31 mm / u 3.50 vs Karamba `validate` 182.53 mm / u 3.59 (CHS 114.3×4),
and 20.70 mm / 0.668 vs 20.85 mm / 0.664 (CHS 193.7×8), same verdicts.
