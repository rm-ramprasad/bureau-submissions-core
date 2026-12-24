# Data model: the LOS and Submissions on one set of customer tables

Decisions: [ADR 0005](adr/0005-los-module-and-shared-database.md) (rules) and
[ADR 0006](adr/0006-los-data-model.md) (fields). GitHub draws the diagrams below.

## 1. How data flows

```mermaid
flowchart TB
    subgraph IN["Who writes"]
        LOS["LOS screens<br/>maker edits"]
        CHK{"Checker<br/>approves?"}
        HIST["Excel upload<br/>one-time history load"]
    end

    CR[("los_change_request<br/>pending edits")]

    subgraph DM["CUSTOMER TABLES: the single transactional layer (dm_*)<br/>always current, approved data only"]
        S["dm_sanction + holders, guarantors,<br/>addresses, IDs, securities, assets"]
        T["dm_sanction_terms, _fee,<br/>_condition, _existing_facility"]
    end

    LMS[("LMS<br/>position views vw_pos_*")]

    subgraph OUT["Who reads"]
        DOC["LOS documents<br/>sanction letter, agreement, deeds"]
        EXT["Submissions extract<br/>Approved sanctions only"]
    end

    C[("c_* snapshot<br/>frozen copy per run")]
    F["Bureau files<br/>CIBIL, CRIF, NeSL …"]

    LOS --> CR --> CHK
    CHK -- yes --> DM
    CHK -- no --> LOS
    HIST --> DM
    DM --> DOC
    DM --> EXT
    LMS --> EXT
    EXT --> C --> F
```

- **One source of truth:** the `dm_` tables. Nobody edits anything downstream of them.
- `los_change_request` holds an edit until it is approved; then it is applied to `dm_` in one step.
- `c_*` is not a data model of its own: it is the copy of `dm_` plus the LMS position taken when a run starts, so the
  run's validation and file use the same data.
- **Retired:** the source views `vw_consumer_*` / `vw_commercial_*` as a request's data source (ADR 0005, points
  19 to 21).

## 2. The customer tables

Key columns only. **NEW** marks a table or column added for the LOS; everything else exists today.

```mermaid
erDiagram
    dm_sanction ||--o{ dm_sanction_holder : "joint holders, co-borrowers"
    dm_sanction ||--o{ dm_sanction_identifier : "PAN, CIN, …"
    dm_sanction ||--o{ dm_sanction_address : "registered, business, …"
    dm_sanction ||--o{ dm_sanction_phone : ""
    dm_sanction ||--o{ dm_sanction_email : ""
    dm_sanction ||--o{ dm_sanction_guarantor : "personal, corporate"
    dm_sanction ||--o{ dm_sanction_relationship : "directors, partners"
    dm_sanction ||--o{ dm_sanction_security : "primary, collateral"
    dm_sanction ||--o{ dm_sanction_nesl_security : "assets, one row each"
    dm_sanction ||--o{ dm_sanction_cheque : "dishonoured cheques"
    dm_sanction ||--o{ dm_sanction_account : "LMS accounts"
    dm_sanction ||--o| dm_sanction_terms : "NEW terms as sanctioned"
    dm_sanction ||--o{ dm_sanction_fee : "NEW"
    dm_sanction ||--o{ dm_sanction_condition : "NEW"
    dm_sanction ||--o{ dm_sanction_existing_facility : "NEW"
    dm_sanction ||--o{ los_change_request : "NEW pending edits"
    dm_sanction_account ||--o{ vw_pos_account_position : "LMS position by date"

    dm_sanction {
        bigint sanction_id PK
        string sanction_ref_key UK "sanction letter no."
        string full_name "borrower"
        string legal_constitution
        string payment_frequency
        string contact_person_name
        string status "NEW Draft..Approved"
        string contact_person_designation "NEW"
        string authorised_signatory_name "NEW"
        string authorised_signatory_designation "NEW"
    }
    dm_sanction_terms {
        bigint sanction_id PK "NEW table"
        date sanction_date
        string loan_type
        string facility_name
        decimal sanctioned_amount
        decimal interest_rate
        int tenor_months
        int emi_count
        decimal emi_amount
        date agreement_date
        date execution_date
        string place_of_execution
    }
    dm_sanction_fee {
        bigint sanction_id PK "NEW table"
        int seq PK
        string fee_code "processing, CERSAI, …"
        decimal amount
        decimal percent
        bit include_in_apr
    }
    dm_sanction_condition {
        bigint sanction_id PK "NEW table"
        int seq PK
        string kind "specific, precedent, …"
        string text
        string status
    }
    dm_sanction_existing_facility {
        bigint sanction_id PK "NEW table"
        int seq PK
        string facility_name
        decimal limit_amount
        decimal outstanding_amount
    }
    dm_sanction_guarantor {
        bigint sanction_id PK
        int seq PK "Guarantor 1, 2, …"
        string related_type "personal or corporate"
        string full_name
        string pan
        string email "NEW"
        string relative_name "NEW S/o, C/o"
        string designation "NEW"
        decimal guarantee_amount "NEW"
    }
    dm_sanction_security {
        bigint sanction_id PK
        int seq PK
        string security_classification "primary or collateral"
        decimal security_value
        string description "NEW"
    }
    dm_sanction_nesl_security {
        bigint sanction_id PK
        int seq PK
        string asset_type
        string asset_id "serial or reg. no."
        string description
        decimal security_value
        string location "NEW"
    }
    dm_sanction_account {
        bigint account_id PK
        string account_number UK
        bigint sanction_id FK
        decimal sanctioned_amount "per account, from LMS"
    }
    los_change_request {
        bigint request_id PK "NEW workflow table"
        bigint sanction_id FK
        string maker
        string checker
        string state "pending, approved, rejected"
    }
```

Not drawn, unchanged: `dm_sanction_holder`, `_identifier`, `_address`, `_phone`, `_email`, `_relationship` and
`_cheque` columns; `dm_change_log` (history of every applied change); the `ref_code` lists for the dropdowns.
