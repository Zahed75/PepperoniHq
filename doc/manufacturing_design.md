# Pepperoni Ltd. – Odoo 19 Central Kitchen Manufacturing Design

## 1. Objective

Produce all food items in **one central kitchen at HQ** and distribute to **14 outlets** via internal transfers. Outlets only sell; they do not manufacture. The design supports **three production departments** at HQ:

| Department | Work Center | Responsibility |
|------------|-------------|----------------|
| Bakery | `WC-BAKERY` | Bakes bases, layers, dough, bread, buns |
| Icing | `WC-ICING` | Finishes cakes, glazing, toppings, decoration |
| Hot Meal | `WC-HOT` | Cooks hot meals, gravies, proteins, rice, sides |

The design is scalable to **1,000+ products** using product templates, multi-level BoMs, product categories, and standard routes.

---

## 2. Product & Naming Conventions

Use a clear prefix so users can tell the level of a product at a glance:

| Prefix | Level | Example | Stocked? | Sold in POS? |
|--------|-------|---------|----------|--------------|
| `RM-` | Raw Material | `RM-Flour`, `RM-Sugar`, `RM-Chicken` | Yes | No |
| `SFG-` | Semi-Finished Good | `SFG-Cake Base 1kg`, `SFG-Gravy Base`, `SFG-Paratha Dough` | Yes | No |
| `FG-` | Finished Good | `FG-Chocolate Cake 1kg`, `FG-Chicken Biryani` | Yes | Yes |
| `SVC-` | Service / Non-stock | `SVC-Delivery Charge` | No | Yes |

### Product Type Rules
- **RM & SFG**: `Product Type = Storable Product`, `Costing = FIFO`, `Routes = Buy / Manufacture`
- **FG**: `Product Type = Storable Product`, `Costing = FIFO`, `Routes = Manufacture`
- **SVC**: `Product Type = Service`

---

## 3. Product Category Hierarchy

Categories drive cost of goods sold (COGS) accounts, inventory valuation, and automatic routes.

```
Food & Beverages (parent)
├── Raw Materials (RM)
│   ├── Bakery RM
│   ├── Icing RM
│   └── Hot Meal RM
├── Semi-Finished Goods (SFG)
│   ├── Bakery SFG
│   ├── Icing SFG
│   └── Hot Meal SFG
└── Finished Goods (FG)
    ├── Bakery FG
    │   ├── Cakes
    │   ├── Pastries
    │   └── Bread & Buns
    ├── Icing FG
    │   ├── Decorated Cakes
    │   └── Cupcakes
    └── Hot Meal FG
        ├── Biryani & Rice
        ├── Curries & Gravies
        ├── Paratha & Bread
        └── Platters
```

### Category Accounting Settings (per company)

| Property | Account Type | Purpose |
|----------|--------------|---------|
| Income Account | `income` | POS / invoice revenue account |
| Expense Account | `expense_direct_cost` | COGS for this category (P&L "Cost of Revenue") |
| Stock Valuation Account | `asset_current` | Inventory asset on balance sheet |
| Stock Input Account | `asset_current` | Goods received not yet invoiced |
| Stock Output Account | `asset_current` | Goods delivered not yet invoiced |
| Stock Journal | `Inventory Valuation` | Journal for automated inventory entries |

> **Important:** Use **FIFO** costing and **Automated Inventory Valuation** so every layer of RM / SFG / FG is costed correctly.

---

## 4. Warehouses & Locations

Only **HQ** has manufacturing and a full warehouse. Each outlet has a stock location only.

### Structure

| Warehouse | Code | Locations | Company |
|-----------|------|-----------|---------|
| **HQ Central Kitchen** | `WHQ` | `WHQ/Stock`, `WHQ/WIP/Bakery`, `WHQ/WIP/Icing`, `WHQ/WIP/Hot`, `WHQ/Scrap`, `WHQ/Transit` | Pepperoni Ltd. (HQ) |
| **Dhanmondi Flagship** | `DHNMD` | `DHNMD/Stock` | Dhanmondi Flagship |
| ... | ... | `Outlet/Stock` | ... |

### Location Types
- `WHQ/Stock` — `Internal Location`
- `WHQ/WIP/*` — `Internal Location` (used by MO to consume SFGs and produce FGs)
- `WHQ/Transit` — `Transit Location` (for internal transfer to outlets)
- `Outlet/Stock` — `Internal Location`

### Routes
| Route | Action | From | To | Trigger |
|-------|--------|------|----|---------|
| Buy | Purchase Receipt | Vendor | `WHQ/Stock` | Purchase Order |
| Manufacture | MO Production | `WHQ/Stock` / `WHQ/WIP/*` | `WHQ/Stock` | Manufacturing Order |
| Internal Transfer | Internal Transfer | `WHQ/Stock` | `Outlet/Stock` | Transfer Order / Inter-company SO/PO |
| Scrap | Scrap move | `WHQ/Stock` / `WHQ/WIP/*` | `WHQ/Scrap` | Scrap button |

> For inter-company transfers to outlets, keep using the existing `secret_hq_intercompany` flow (HQ SO → Outlet PO) so transfer pricing is locked at cost.

---

## 5. Work Centers & Operations

### Work Centers (HQ only)

| Code | Name | Department | Cost per Hour | Capacity | OEE Target |
|------|------|------------|---------------|----------|------------|
| `WC-BAKERY` | Bakery Production | Bakery | BDT 0.00* | 1 | 100% |
| `WC-ICING` | Icing & Decoration | Icing | BDT 0.00* | 1 | 100% |
| `WC-HOT` | Hot Meal Production | Hot Meal | BDT 0.00* | 1 | 100% |

*Set `costs_hour` later if you want labor/overhead cost roll-up. For now it can be 0 because raw material cost is the main cost driver.*

### Operations (reusable templates)

| Operation | Work Center | Duration | Description |
|-----------|-------------|----------|-------------|
| `OP-BAKE` | Bakery | 60 min | Bake / cook base |
| `OP-COOL` | Bakery | 30 min | Cool down before icing |
| `OP-ICING` | Icing | 30 min | Apply icing, glaze, topping |
| `OP-DECORATE` | Icing | 20 min | Final decoration |
| `OP-PREP` | Hot Meal | 30 min | Marinate / prep ingredients |
| `OP-COOK` | Hot Meal | 45 min | Cook main item |
| `OP-ASSEMBLE` | Hot Meal | 15 min | Portion / pack |
| `OP-QC` | Any | 10 min | Quality check |

---

## 6. Multi-Level Bills of Materials (BoMs)

### Principle
- **No raw material duplication** between SFG and FG.
- A **SFG BoM** only consumes raw materials.
- A **FG BoM** only consumes SFGs (and maybe a final RM like packaging).
- This gives accurate **cost roll-up** at every level.

### Example 1: FG-Chocolate Cake 1kg

```
FG-Chocolate Cake 1kg (BoM type: Manufacture, 1 unit)
├── SFG-Cake Base 1kg ......... 1
├── SFG-Chocolate Icing ......... 0.4 kg
├── RM-Cake Box ................. 1
└── RM-Ribbon ................... 1
```

Where:

```
SFG-Cake Base 1kg (BoM type: Manufacture, 1 unit)
├── RM-Flour .................. 0.5 kg
├── RM-Sugar .................. 0.2 kg
├── RM-Egg .................... 3
├── RM-Butter ................. 0.1 kg
├── RM-Cocoa Powder ........... 0.05 kg
└── RM-Baking Powder .......... 0.01 kg

SFG-Chocolate Icing (BoM type: Manufacture, 1 kg)
├── RM-Icing Sugar ............ 0.5 kg
├── RM-Butter ................. 0.2 kg
├── RM-Cocoa Powder ........... 0.1 kg
└── RM-Cream ................... 0.2 kg
```

**Operations on FG-Chocolate Cake BoM:**
1. `OP-ICING` on WC-ICING (30 min)
2. `OP-DECORATE` on WC-ICING (20 min)
3. `OP-QC` on WC-ICING (10 min)

**Operations on SFG-Cake Base BoM:**
1. `OP-BAKE` on WC-BAKERY (60 min)
2. `OP-COOL` on WC-BAKERY (30 min)
3. `OP-QC` on WC-BAKERY (10 min)

### Example 2: FG-Chicken Biryani

```
FG-Chicken Biryani (BoM type: Manufacture, 1 unit)
├── SFG-Marinated Chicken ...... 0.3 kg
├── SFG-Steamed Rice ........... 0.5 kg
├── SFG-Biryani Gravy .......... 0.2 kg
├── RM-Foil Container .......... 1
└── RM-Napkin .................. 1
```

Where:

```
SFG-Marinated Chicken (BoM type: Manufacture, 1 kg)
├── RM-Chicken ................. 1 kg
├── RM-Yogurt .................. 0.1 kg
├── RM-Ginger-Garlic Paste ..... 0.05 kg
└── RM-Spice Mix ............... 0.05 kg

SFG-Steamed Rice (BoM type: Manufacture, 1 kg)
├── RM-Basmati Rice ............ 1 kg
├── RM-Water ................... 1.5 L
└── RM-Salt .................... 0.01 kg

SFG-Biryani Gravy (BoM type: Manufacture, 1 kg)
├── RM-Onion ................... 0.3 kg
├── RM-Tomato .................. 0.2 kg
├── RM-Ghee .................... 0.1 kg
└── RM-Spice Mix ............... 0.1 kg
```

**Operations on FG-Chicken Biryani BoM:**
1. `OP-COOK` on WC-HOT (45 min)
2. `OP-ASSEMBLE` on WC-HOT (15 min)
3. `OP-QC` on WC-HOT (10 min)

### BoM Best Practices
- Always set a **default BoM** per product (`Priority = 1`).
- Use the **same Unit of Measure** across RM → SFG → FG where possible to avoid conversion errors.
- Add `Scrap %` only at the SFG level where actual waste is measured.
- For 1,000+ products, create BoMs from import templates using a CSV import.

---

## 7. Manufacturing Order Flow (HQ)

### Step-by-Step
1. **Planning**
   - Create a Manufacturing Order (MO) for the required FG quantity.
   - Odoo auto-generates Work Orders (WOs) based on the BoM operations.
2. **Issue RM to WIP**
   - On MO confirmation, raw materials are reserved from `WHQ/Stock`.
   - When the first WO starts, consume RMs into `WHQ/WIP/Bakery` (or Hot/Icing).
3. **Produce SFG**
   - Complete the SFG Work Orders; Odoo posts SFG into `WHQ/Stock`.
4. **Produce FG**
   - Create the FG MO and consume the SFGs.
   - Complete WOs; Odoo posts FG into `WHQ/Stock`.
5. **Transfer to Outlet**
   - Use Internal Transfer or inter-company SO/PO to move FG from `WHQ/Stock` to `Outlet/Stock`.

### FIFO Cost Flow
Because every product uses FIFO:
- RM purchase cost flows into SFG cost.
- SFG cost flows into FG cost.
- FG cost flows into COGS at the outlet when the POS sale is invoiced.

Odoo automatically produces the correct journal entries:
- Production: `WHQ/WIP/*` ↔ `WHQ/Stock` (no P&L impact at this stage)
- Sale: `Revenue` and `COGS` (expense_direct_cost) are posted on invoice validation.

---

## 8. Accounting Integration

### Required Accounts per Company (HQ + Outlets)

| Account | Type | Purpose |
|---------|------|---------|
| Inventory Valuation | `asset_current` | Stock value of RM, SFG, FG |
| Stock Input | `asset_current` | GRNI / receipts pending invoicing |
| Stock Output | `asset_current` | Deliveries pending invoicing |
| Work-In-Progress | `asset_current` | Value of partially completed MOs |
| Cost of Revenue | `expense_direct_cost` | P&L COGS line |
| Revenue | `income` | POS/invoice income |
| Scrap/Loss | `expense` | Waste write-offs |

### Important Setting
In `res.company`:
- `account_production_wip_account_id` → WIP asset account
- `account_production_wip_overhead_account_id` → overhead account (optional)
- `income_account_id` / `expense_account_id` → defaults for product categories

### Journal Entries (FIFO, Automated)

1. **Purchase RM**
   ```
   Dr Inventory Valuation
   Cr Accounts Payable
   ```
2. **Produce SFG from RM**
   ```
   Dr SFG Inventory Valuation
   Cr RM Inventory Valuation
   ```
3. **Produce FG from SFG**
   ```
   Dr FG Inventory Valuation
   Cr SFG Inventory Valuation
   ```
4. **Transfer FG to Outlet**
   ```
   Dr Outlet Inventory Valuation
   Cr HQ Inventory Valuation
   ```
5. **Sell at Outlet (POS)**
   ```
   Dr Cash / Bank / Receivable
   Cr Revenue
   Dr COGS (expense_direct_cost)
   Cr Inventory Valuation
   ```

---

## 9. Reporting & KPIs

### Odoo Standard Reports
- **BoM Structure & Cost**: *Manufacturing → Reporting → BoM Structure*
- **Manufacturing Orders**: *Manufacturing → Reporting → MO Status*
- **Work Center Load**: *Manufacturing → Planning → Work Center Load*
- **Inventory Valuation**: *Inventory → Reporting → Inventory Valuation* (FIFO layers)
- **P&L by Outlet**: *Accounting → Reporting → Profit and Loss → Horizontal Group by Company*

### Custom KPIs to Add Later
- Production yield: `(actual FG quantity) / (BoM expected quantity)`
- WIP days: average time from MO confirm to MO done
- Scrap % per department
- Cost per serving / cost per kg

---

## 10. Implementation Checklist

### Phase 1 – Master Data (1–2 days)
- [ ] Enable `mrp`, `mrp_account`, `mrp_workorder`, `stock`, `purchase`, `sale` modules.
- [ ] Create product categories: `RM`, `SFG`, `FG` with correct FIFO + automated valuation accounts.
- [ ] Create HQ warehouse with locations: `Stock`, `WIP/Bakery`, `WIP/Icing`, `WIP/Hot`, `Scrap`, `Transit`.
- [ ] Create three work centers: `WC-BAKERY`, `WC-ICING`, `WC-HOT`.
- [ ] Create reusable operations: `OP-BAKE`, `OP-COOL`, `OP-ICING`, `OP-DECORATE`, `OP-PREP`, `OP-COOK`, `OP-ASSEMBLE`, `OP-QC`.

### Phase 2 – Products (3–5 days)
- [ ] Create RMs with suppliers and cost prices.
- [ ] Create SFGs with their BoMs (consume only RMs).
- [ ] Create FGs with their BoMs (consume only SFGs + packaging RMs).
- [ ] Set POS categories on FG products so they appear in the POS.

### Phase 3 – Testing (2–3 days)
- [ ] Create one MO for each department and confirm Work Orders are generated.
- [ ] Complete an SFG MO and verify FIFO cost.
- [ ] Complete an FG MO and verify cost roll-up from SFG.
- [ ] Transfer FG to an outlet and sell in POS; verify COGS.
- [ ] Check P&L shows Revenue, Cost of Revenue, Gross Profit, Operating Expenses, Net Profit.

### Phase 4 – Scale (ongoing)
- [ ] Prepare CSV import templates for 1,000+ products and BoMs.
- [ ] Train production staff on MO/WO screens.
- [ ] Review Work Center Load weekly and adjust capacity.

---

## 11. Notes for Maintenance

- **Never duplicate raw materials** in an SFG and FG BoM at the same time. Always go through an SFG.
- **Keep BoM units consistent** (e.g., kg for solids, L for liquids, pieces for eggs/boxes).
- **Review FIFO layers** after every purchase price change.
- **Archive, do not delete**, old BoMs and products so historical MOs remain traceable.
- Use **product templates** to avoid setting every product manually.

---

## 12. Example Data to Create Manually in Odoo

### Work Centers
| Name | Code | Cost/hour | Company |
|------|------|-----------|---------|
| Bakery Production | `WC-BAKERY` | 0 | Pepperoni Ltd. |
| Icing & Decoration | `WC-ICING` | 0 | Pepperoni Ltd. |
| Hot Meal Production | `WC-HOT` | 0 | Pepperoni Ltd. |

### Locations
| Location | Parent | Type | Barcode |
|----------|--------|------|---------|
| WHQ/WIP/Bakery | WHQ | Internal | WIP-BAKERY |
| WHQ/WIP/Icing | WHQ | Internal | WIP-ICING |
| WHQ/WIP/Hot | WHQ | Internal | WIP-HOT |
| WHQ/Scrap | WHQ | Internal | SCRAP |
| WHQ/Transit | HQ Warehouse | Transit | TRANSIT |

### Product Categories
| Name | Parent | Income Account | Expense Account | Costing | Valuation |
|------|--------|----------------|-----------------|---------|-----------|
| Raw Materials | Food & Beverages | Revenue | COGS | FIFO | Automated |
| Semi-Finished Goods | Food & Beverages | Revenue | COGS | FIFO | Automated |
| Finished Goods | Food & Beverages | Revenue | COGS | FIFO | Automated |

This document should be reviewed before any mass import. Once approved, the master data can be built in Odoo 19 using the exact structure above.
