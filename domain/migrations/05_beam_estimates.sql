-- Verified warp-beam estimates and immutable per-order gram lines.
CREATE TABLE beam_estimates (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    grams INTEGER NOT NULL
        CHECK (grams >= 1),
    threading_grams INTEGER NOT NULL
        CHECK (threading_grams >= 1),
    threading_to TEXT NOT NULL
        CHECK (length(threading_to) BETWEEN 1 AND 500),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE beam_estimate_lines (
    beam TEXT NOT NULL
        REFERENCES beam_estimates(code),
    order_code TEXT NOT NULL
        REFERENCES weave_orders(code)
        CHECK (length(order_code) BETWEEN 1 AND 500),
    class_group TEXT NOT NULL
        CHECK (length(class_group) BETWEEN 1 AND 500),
    meters REAL NOT NULL
        CHECK (meters BETWEEN 0.1 AND 200),
    motif TEXT NOT NULL
        REFERENCES jacquard_motifs(code)
        CHECK (length(motif) BETWEEN 1 AND 500),
    motif_revision INTEGER NOT NULL
        CHECK (motif_revision >= 1),
    grams_per_m REAL NOT NULL
        CHECK (grams_per_m BETWEEN 1 AND 300),
    grams INTEGER NOT NULL
        CHECK (grams >= 0),
    threading_grams INTEGER NOT NULL
        CHECK (threading_grams >= 0),
    PRIMARY KEY (beam, order_code)
);
CREATE TRIGGER beam_estimate_cannot_change
BEFORE UPDATE ON beam_estimates
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'verified beam estimates are immutable');
END;
CREATE TRIGGER beam_estimate_cannot_disappear
BEFORE DELETE ON beam_estimates
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'verified beam estimates cannot be deleted');
END;
CREATE TRIGGER beam_estimate_line_cannot_change
BEFORE UPDATE ON beam_estimate_lines
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'verified beam lines are immutable');
END;
CREATE TRIGGER beam_estimate_line_cannot_disappear
BEFORE DELETE ON beam_estimate_lines
FOR EACH ROW
BEGIN
    SELECT RAISE(ABORT, 'verified beam lines cannot be deleted');
END;
