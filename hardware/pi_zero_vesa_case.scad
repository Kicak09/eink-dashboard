// ============================================================================
// Przystawka 3D VESA 75x75 mm dla Raspberry Pi Zero W (10.1" E-Ink Monitor)
// Parametry zgodne ze specyfikacją projektu (specyfikacja_eink.md, pkt 3)
// ============================================================================

part = "both"; // "box" | "lid" | "both"

// Obrys puszki
box_w = 96.0;
box_h = 96.0;
inner_depth = 16.0;
wall = 2.0;
floor_t = 3.6;

// Fasolki VESA 75 x 75 mm (śruby M4)
vesa_pitch = 75.0;
slot_w = 4.6;
slot_len = 7.5;
head_d = 8.8;
head_h = 3.0;
thin_knockout = false; // true = cienka zaślepka 0.4 mm do wyłamania

// Pokrywka suwliwa
tolerance = 0.25;
stopper_h = 0.4;
lid_t = 2.0;

// Raspberry Pi Zero W (65 x 30 mm) — kieszeń snap-fit bez śrubek M2.5
pi_w = 65.4;
pi_h = 30.4;
pi_rail_h = 4.5;
pi_rail_t = 1.6;

$fn = 40;

outer_h = floor_t + inner_depth + lid_t + 1.4;

module rounded_slot(w, len, h) {
    hull() {
        translate([-(len - w) / 2, 0, 0]) cylinder(d = w, h = h);
        translate([ (len - w) / 2, 0, 0]) cylinder(d = w, h = h);
    }
}

module vesa_slots() {
    for (sx = [-1, 1], sy = [-1, 1]) {
        translate([sx * vesa_pitch / 2, sy * vesa_pitch / 2, 0]) {
            // Przelotowa fasolka M4
            z_start = thin_knockout ? 0.4 : -0.5;
            translate([0, 0, z_start])
                rounded_slot(slot_w, slot_len, floor_t + 1.0);
            // Pogłębienie na łeb śruby od wewnątrz
            translate([0, 0, floor_t - head_h])
                rounded_slot(head_d, slot_len + (head_d - slot_w), head_h + 0.6);
        }
    }
}

module pi_pocket() {
    // Prowadnice snap-fit na środku dna obudowy (bez śrubek M2.5)
    py_bottom = -pi_h / 2 - pi_rail_t;
    py_top = pi_h / 2;

    // Dolna i górna prowadnica
    translate([-pi_w / 2, py_bottom, floor_t])
        cube([pi_w, pi_rail_t, pi_rail_h]);
    translate([-pi_w / 2, py_top, floor_t])
        cube([pi_w, pi_rail_t, pi_rail_h]);

    // Boczne ograniczniki (z przerwą na kartę microSD po prawej)
    translate([-pi_w / 2 - pi_rail_t, -pi_h / 2, floor_t])
        cube([pi_rail_t, pi_h, pi_rail_h]);
    translate([pi_w / 2, -pi_h / 2, floor_t])
        cube([pi_rail_t, 7.0, pi_rail_h]);
    translate([pi_w / 2, pi_h / 2 - 7.0, floor_t])
        cube([pi_rail_t, 7.0, pi_rail_h]);
}

module main_box() {
    difference() {
        union() {
            // Główna bryła zewnętrzna
            translate([-box_w / 2, -box_h / 2, 0])
                cube([box_w, box_h, outer_h]);
        }

        // Wnętrze puszki
        translate([-(box_w / 2 - wall), -(box_h / 2 - wall), floor_t])
            cube([box_w - 2 * wall, box_h - 2 * wall, outer_h]);

        // Rowki pod pokrywkę suwliwą (wsuwana od góry +Y)
        groove_z = floor_t + inner_depth;
        translate([-(box_w / 2 - wall / 2), -(box_h / 2 - wall), groove_z])
            cube([box_w - wall, box_h - wall + 1.0, lid_t + tolerance]);

        // Otwarcie górnej krawędzi pod wsunięcie pokrywki
        translate([-(box_w / 2 - wall), box_h / 2 - wall - 0.5, groove_z])
            cube([box_w - 2 * wall, wall + 1.5, outer_h]);

        // Fasolki VESA 75 x 75 mm
        vesa_slots();

        // Wycięcie na porty na dolnej krawędzi (mini-HDMI, micro-USB OTG, micro-USB PWR)
        translate([-28, -box_h / 2 - 0.5, floor_t + 1.0])
            cube([56, wall + 1.0, 10.5]);

        // Szczeliny wentylacyjne na bokach
        for (i = [-2 : 2]) {
            translate([-box_w / 2 - 0.5, i * 10 - 1.5, floor_t + 4.5])
                cube([wall + 1.0, 3.0, 8.0]);
            translate([box_w / 2 - wall - 0.5, i * 10 - 1.5, floor_t + 4.5])
                cube([wall + 1.0, 3.0, 8.0]);
        }
    }

    // Kieszeń snap-fit dla Raspberry Pi Zero W
    pi_pocket();
}

module sliding_lid() {
    lid_w = box_w - wall - 2 * tolerance;
    lid_l = box_h - wall - tolerance;

    difference() {
        union() {
            // Płytka pokrywki
            translate([-lid_w / 2, -lid_l / 2, 0])
                cube([lid_w, lid_l, lid_t]);

            // Stoperek 0.4 mm zapobiegający wysuwaniu
            translate([-12, lid_l / 2 - 4.0, lid_t])
                cube([24, 2.0, stopper_h]);
        }

        // Wcięcie na palec do wysuwania pokrywki
        translate([0, lid_l / 2 - 12, -0.5])
            cylinder(d = 16, h = lid_t + 1.0);

        // Kratka wentylacyjna w pokrywce
        for (i = [-3 : 3]) {
            translate([-22, i * 8 - 1.2, -0.5])
                cube([44, 2.4, lid_t + 1.0]);
        }
    }
}

if (part == "box") {
    main_box();
} else if (part == "lid") {
    sliding_lid();
} else {
    main_box();
    translate([box_w + 12, 0, 0])
        sliding_lid();
}
