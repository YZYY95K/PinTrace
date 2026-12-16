// Only invoked by build.py on a fresh editor or a copy in its new workspace.
const { name, action } = __CLI__.args;
const project = eda.dmt_Project;
const schematic = eda.dmt_Schematic;
const editor = eda.dmt_EditorControl;
const components = eda.sch_PrimitiveComponent;
const wires = eda.sch_PrimitiveWire;
const env = eda.sys_Environment;

function need(ok, step) {
    if (!ok) throw new Error(step);
}

function checkMode() {
    need(env.isClient() && env.isJLCEDAProEdition() && env.isOnlineMode() === false &&
        (env.isHalfOfflineMode() || env.isOfflineMode()), "mode");
}

async function createProject() {
    need(!(await project.getCurrentProjectInfo()), "editor-in-use");
    need(env.isHalfOfflineMode(), "system-catalog");
    const id = await project.createProject(
        name, name, undefined, undefined, "PinTrace connectivity fixture", undefined, "eprj3"
    );
    need(id, "create-project");
    // The workspace can still be indexing the new project after creation.
    for (let i = 0; i < 10; i++) {
        if ((await project.getProjectInfo(id))?.friendlyName === name) break;
        await new Promise(resolve => eda.sys_Timer.setTimeoutTimer("fixture-" + Math.random(), 400, resolve));
    }
    need((await project.getProjectInfo(id))?.friendlyName === name, "index-project");
    checkMode();
    need(!(await project.getCurrentProjectInfo()) && await project.openProject(id), "open-project");
    need(await project.waitForReady(id, 15000), "project-ready");
    const current = await project.getCurrentProjectInfo();
    need(current?.uuid === id && current.friendlyName === name, "new-tree");
    // The desktop client can add its first board asynchronously after openProject.
    // Poll only this new project's tree, then create any missing items exactly once.
    async function waitFor(read) {
        for (let i = 0; i < 10; i++) {
            if (await read()) return true;
            await new Promise(resolve => eda.sys_Timer.setTimeoutTimer("fixture-" + Math.random(), 500, resolve));
            need(await project.waitForReady(id, 15000), "project-ready");
        }
        return Boolean(await read());
    }
    const hasSheet = await waitFor(async () => (await schematic.getAllSchematicsInfo()).length);
    if (!hasSheet) {
        need(await schematic.createSchematic(), "create-schematic");
        need(await project.waitForReady(id, 15000), "schematic-ready");
    }
    const sheets = await schematic.getAllSchematicsInfo();
    need(sheets.length === 1 && sheets[0].parentProjectUuid === id, "new-schematic");
    const sheet = sheets[0].uuid;
    const hasPage = await waitFor(async () => (await schematic.getSchematicInfo(sheet))?.page.length);
    if (!hasPage) {
        need(await schematic.createSchematicPage(sheet), "create-page");
        need(await project.waitForReady(id, 15000), "page-ready");
    }
}

async function openPage() {
    // The CLI can return a window before its project has become current.
    let current;
    for (let attempt = 0; attempt < 40; attempt++) {
        current = await project.getCurrentProjectInfo();
        if (current?.uuid) break;
        await new Promise(resolve => eda.sys_Timer.setTimeoutTimer("fixture-" + Math.random(), 500, resolve));
    }
    need(current?.uuid && current.friendlyName === name, "project-name");
    need(await project.waitForReady(current.uuid, 15000), "project-ready");
    need((await project.getCurrentProjectInfo())?.uuid === current.uuid, "project-changed");
    const sheets = await schematic.getAllSchematicsInfo();
    need(sheets.length === 1 && sheets[0].itemType === "Schematic" &&
        sheets[0].parentProjectUuid === current.uuid && sheets[0].page.length === 1, "sheet-count");
    const sheet = sheets[0], page = sheet.page[0];
    need(page?.uuid && page.parentSchematicUuid === sheet.uuid, "page-owner");
    const tab = await editor.openDocument(page.uuid);
    need(tab && await editor.waitForDocumentReady(tab, 15000) &&
        await editor.activateDocument(tab), "page-activation");
    const doc = await eda.dmt_SelectControl.getCurrentDocumentInfo();
    need(doc?.parentProjectUuid === current.uuid && doc.uuid === page.uuid, "active-page");
    checkMode();
    return { current, sheet, page };
}

// Placement units are those of the public schematic API. Every symbol has two pins.
const layout = {
    J1:  ["C124375", 220, 565, 0, true],
    J2:  ["C124375", 720, 565, 0, false],
    R1:  ["C25804", 360, 470, 270, false],
    R2:  ["C25804", 580, 470, 270, false],
    JP1: ["C21189", 470, 620, 0, false],
    JP2: ["C21189", 470, 520, 0, false],
    J3:  ["C124375", 220, 335, 0, true],
    R3:  ["C21190", 360, 300, 270, false],
    R4:  ["C25804", 580, 300, 270, false],
};

async function place() {
    need(!(await components.getAll("part", false)).length, "nonempty-sheet");
    const catalog = eda.lib_Device;
    const jumper = await catalog.getByLcscIds("C21189");
    need(jumper?.libraryUuid, "standard-library");
    // C124375 also has a generic entry without a manufacturer. Check the exact model.
    const found = await catalog.search("B-2100S02P-A110", jumper.libraryUuid, undefined, 2, 6, 1);
    const matched = found.filter(d => d.libraryUuid === jumper.libraryUuid &&
        d.otherProperty?.["Supplier Part"] === "C124375" &&
        d.otherProperty?.["Manufacturer Part"] === "B-2100S02P-A110");
    need(matched.length === 1, "connector-model");
    const devices = new Map([["C124375", matched[0]], ["C21189", jumper]]);
    for (const [ref, [sku, x, y, rotation, mirror]] of Object.entries(layout)) {
        if (!devices.has(sku)) devices.set(sku, await catalog.getByLcscIds(sku));
        const device = devices.get(sku);
        need(device?.otherProperty?.["Supplier Part"] === sku, "catalog-part");
        const symbol = await eda.lib_Symbol.getGeometry(device.symbolUuid, device.libraryUuid);
        need(symbol?.pins.length === 2, "symbol-pins");
        const part = await components.create(device, x, y, undefined, rotation, mirror);
        need(part, "place-part");
        const renamed = await components.modify(part.getState_PrimitiveId(), { designator: ref });
        need(renamed?.getState_Designator() === ref, "set-reference");
    }
}

async function readParts() {
    const pins = {}, positions = {};
    for (const part of await components.getAll("part", false)) {
        const ref = part.getState_Designator();
        need(Object.hasOwn(layout, ref) && !pins[ref] &&
            part.getState_SupplierId() === layout[ref][0], "unexpected-part");
        const found = await components.getAllPinsByPrimitiveId(part.getState_PrimitiveId());
        need(found.length === 2, "unexpected-pins");
        pins[ref] = Object.fromEntries(found.map(pin => [
            pin.getState_PinNumber(), [pin.getState_X(), pin.getState_Y()]
        ]));
        need(pins[ref][1] && pins[ref][2], "pin-numbers");
        positions[ref] = [part.getState_X(), part.getState_Y()];
    }
    return { pins, positions };
}

async function link(net, ...points) {
    const line = points.flat();
    for (let i = 0; i < line.length; i += 2) {
        need(Number.isFinite(line[i]) && Number.isFinite(line[i + 1]), "wire-point");
        need(!i || line[i] === line[i - 2] || line[i + 1] === line[i - 1], "wire-angle");
    }
    need(await wires.create(line, net), "draw-wire");
}

async function route(left, right) {
    need(!(await wires.getAll()).length, "nonempty-wires");
    const { J1, J2, R1, R2, JP1, JP2, J3, R3, R4 } = (await readParts()).pins;
    const x1 = R1[2][0], x2 = R2[2][0], bus = J1[1][1];
    await link(left, J1[1], [x1, bus], R1[2]);
    await link(right, J2[1], [x2, bus], R2[2]);
    for (const jumper of [JP1, JP2]) {
        if (!jumper) continue;
        for (const [n, x] of [[1, x1], [2, x2]]) {
            const y = jumper[n][1];
            const branch = [[x, y]];
            if (y > bus) branch.push([x, bus]);
            await link(undefined, jumper[n], ...branch);
        }
    }
    await link("GND", J1[2], [290, J1[2][1]], [290, 410], [650, 410], [650, J2[2][1]], J2[2]);
    for (const resistor of [R1, R2]) {
        await link(undefined, resistor[1], [resistor[1][0], 410]);
    }
    const last = R4 || R3;
    await link("AUX_SENSE", J3[1], [last[2][0], J3[1][1]], last[2]);
    await link("AUX_RET", J3[2], [290, J3[2][1]], [290, 260], [last[1][0], 260], last[1]);
    if (R4) {
        await link(undefined, R3[2], [R3[2][0], J3[1][1]]);
        await link(undefined, R3[1], [R3[1][0], 260]);
    }
}

async function revise({ remove, move, left, right }) {
    await consistent();
    const { positions } = await readParts();
    for (const [ref, [, x, y]] of Object.entries(layout)) {
        need(positions[ref]?.[0] === x && positions[ref]?.[1] === y, "seed-geometry");
    }
    const oldWires = await wires.getAll();
    need(oldWires.length === 5 && oldWires.map(w => w.getState_Net()).sort().join("/") ===
        "AUX_RET/AUX_SENSE/DST/GND/SRC", "seed-nets");
    need(remove.every(ref => ["JP1", "JP2", "R4"].includes(ref)), "allowed-parts");
    checkMode();
    // Re-route on the owned copy so the CAD engine computes real junctions after moves.
    need(await wires.delete(oldWires.map(w => w.getState_PrimitiveId())), "remove-wires");
    for (const part of await components.getAll("part", false)) {
        const ref = part.getState_Designator();
        const id = part.getState_PrimitiveId();
        if (remove.includes(ref)) {
            need(await components.delete(id), "remove-part");
        } else if (Object.hasOwn(move, ref)) {
            const x = move[ref];
            need(Number.isInteger(x) && x >= 150 && x <= 740, "position");
            need(await components.modify(id, { x }), "relocate");
        }
    }
    await route(left, right);
}

async function consistent() {
    const stable = await eda.sch_Document.waitForAllDocsConsistent({ timeoutMs: 15000 });
    need(stable?.ok, "consistent");
}

async function save(id) {
    await consistent();
    checkMode();
    need(await eda.sch_Document.save(), "save");
    const persisted = await eda.sch_SourceDocument.waitForPersistReady({ projectId: id, timeoutMs: 15000 });
    need(persisted.ok && !persisted.value?.notApplicable, "persist");
}

async function base64(file) {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let chars = "";
    for (let i = 0; i < bytes.length; i += 8192) {
        chars += String.fromCharCode(...bytes.subarray(i, i + 8192));
    }
    return btoa(chars);
}

async function capture({ current, sheet, page }) {
    checkMode();
    await consistent();
    const strict = await eda.sch_Drc.check(true, false, false);
    const drc = await eda.sch_Drc.check(false, false, false);
    const issues = await eda.sch_Drc.check(true, false, true);
    need(strict === true && drc === true && Array.isArray(issues) && !issues.length, "drc");
    const file = await eda.sch_ManufactureData.getNetlistFile("pintrace", "JLCEDA");
    need(file?.size > 0, "netlist");
    const image = await eda.sch_Document.renderRegion({
        projectId: current.uuid, schematicName: sheet.name, pageName: page.name,
        region: { minX: 130, maxX: 810, minY: 210, maxY: 685 }, width: 1500, format: "png",
    });
    need(image.ok && image.value?.size > 0, "preview");
    return {
        strict, drc, issues: issues.length, positions: (await readParts()).positions,
        enet: await base64(file), bytes: file.size,
        png: await base64(image.value), pngBytes: image.value.size,
    };
}

checkMode();
need(/^pintrace-lab-[a-f0-9]{12}$/.test(name), "fixture-name");
need(["seed", "verify", "revise"].includes(action), "action");
if (action === "seed") await createProject();
const context = await openPage();
if (action === "seed") {
    await place();
    await route("SRC", "DST");
    await save(context.current.uuid);
} else if (action === "revise") {
    await revise(__CLI__.args.plan);
    await save(context.current.uuid);
}
return await capture(context);
