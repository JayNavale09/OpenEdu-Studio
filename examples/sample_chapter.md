# Kirchhoff Laws & Capacitor Traps — Revision Vault

## Topic Yield Snapshot

| Concept | Past-Paper Hits (2020-2025) | Avg Marks | Highest-Risk Trap |
| --- | ---: | ---: | --- |
| Kirchhoff Voltage Law (KVL) | 9 | 3.0 | Sign inversion across cells |
| Capacitor Dielectric Insertion | 7 | 2.5 | Using `1/2 CV^2` when disconnected |
| Gauss Law in Conductors | 6 | 3.0 | Inner vs outer surface uniformity |

## 1. Kirchhoff Voltage Law Sign Protocol

Always fix a single traversal arrow before writing loop equations. Never mix terminal polarity with assumed current direction.

> **[CRITICAL TRAP]:** Moving from the positive terminal (`+`) to the negative terminal (`-`) of a cell is a potential **drop** (`-E`), regardless of which way current flows through the branch.

### Examiner Full-Mark Rubric

> **[MODEL RUBRIC]:** 1) Mark branch currents clearly (`M1`). 2) Write loop traversal equation with consistent sign convention (`M1`). 3) Solve simultaneously and retain physical units (`A1`).

```text
Loop rule:  sum(Delta V) = 0
Cell (+ -> -):      Delta V = -E
Resistor (with I):  Delta V = -I * R
```

## 2. Capacitor Dielectric Decision Rule

> **[EXAMINER NOTE]:** First check whether the battery remains **connected** (`V = constant`) or is **disconnected** (`Q = constant`).

- **Disconnected (`Q` fixed):** Capacitance rises `C' = K*C`, voltage drops `V' = V/K`, stored energy drops `U' = U/K`.
- **Connected (`V` fixed):** Capacitance rises `C' = K*C`, charge rises `Q' = K*Q`, stored energy rises `U' = K*U`.
