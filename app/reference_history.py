"""Explicit, case-scoped reference history contract; no guessed source mapping."""
from dataclasses import replace
from datetime import date
from decimal import Decimal
from hashlib import sha256
import json

from app.contracts import Direction, Evidence, Identifier, Invoice, Observation, Party, Source, Totals, decimal_from_wire
from app.fraud import Rule, VerifiedInvoice, _finding, _reference

MAX_HISTORY = 1000


def party_key(party):
    if party is None:
        return None
    fiscal = tuple(sorted(_reference(item.value) for item in party.fiscal_ids))
    return json.dumps(fiscal) if any(fiscal) else _reference(party.name or "") or None


def _text(value, *, optional=False):
    if optional and value is None:
        return None
    if not isinstance(value, str) or not value.strip() or len(value)>512 or not value.isprintable():
        raise ValueError("Historique : texte invalide")
    return value.strip()


def _party(raw):
    if type(raw) is not dict or set(raw) - {"name","fiscal_id","bank_account"} or "name" not in raw:
        raise ValueError("Historique : contrepartie invalide")
    fiscal = _text(raw.get("fiscal_id"),optional=True)
    bank = _text(raw.get("bank_account"),optional=True)
    return Party(_text(raw["name"]),fiscal_ids=(Identifier("fiscal_id",fiscal),) if fiscal else (),
                 bank_ids=(Identifier("bank_account",bank),) if bank else ())


def load(body, *, case_id, client_id):
    if not isinstance(body,bytes) or not 0<len(body)<=1024*1024:
        raise ValueError("Historique JSON : taille maximale 1 Mio")
    try:
        raw=json.loads(body)
    except (ValueError,UnicodeError,RecursionError) as error:
        raise ValueError("Historique JSON illisible") from error
    if type(raw) is not dict or raw.get("schema")!="comptaflow-reference-v1" or set(raw)-{"schema","records","policy"}:
        raise ValueError("Format d’historique non reconnu : utilisez comptaflow-reference-v1 (voir README)")
    records=raw.get("records")
    if not isinstance(records,list) or len(records)>MAX_HISTORY:
        raise ValueError("Historique : liste de 1 000 pièces maximum")
    digest=sha256(body).hexdigest()
    history_case="reference-"+digest
    result=[]
    for index,row in enumerate(records):
        if type(row) is not dict or set(row)-{"reference","issued_on","direction","gross","supplier","customer"} or not {"reference","issued_on","direction","gross","supplier"}.issubset(row):
            raise ValueError(f"Historique : ligne {index+1} invalide")
        identifier=sha256(f"{digest}/{index}".encode()).hexdigest()
        supplier=_party(row["supplier"])
        customer=_party(row["customer"]) if row.get("customer") is not None else None
        gross=decimal_from_wire(row["gross"])
        if not 0<=gross<=Decimal("999999999.999"):
            raise ValueError("Historique : montant TTC invalide")
        evidence=Evidence(identifier,"/gross",Source(history_case,identifier,"reference_history",path=f"/records/{index}"),Observation.OBSERVED)
        invoice=Invoice(1,identifier,1,history_case,client_id,identifier,Direction(row["direction"]),
                        _text(row["reference"]),date.fromisoformat(row["issued_on"]),"TND",supplier,customer,(),
                        Totals(None,None,gross),(evidence,))
        result.append(VerifiedInvoice(invoice,"",party_key(supplier)))
    policy=raw.get("policy",{})
    if type(policy) is not dict or set(policy)-{"review_threshold","threshold_margin_pct","approved_suppliers","related_parties"}:
        raise ValueError("Historique : politique non reconnue")
    threshold=decimal_from_wire(policy["review_threshold"]) if "review_threshold" in policy else None
    margin=decimal_from_wire(policy.get("threshold_margin_pct","5"))
    if threshold is not None and threshold<=0 or not 0<margin<=20:
        raise ValueError("Historique : seuil invalide")
    for key in ("approved_suppliers","related_parties"):
        if key in policy:
            if not isinstance(policy[key],list) or len(policy[key])>MAX_HISTORY:
                raise ValueError("Historique : registre invalide")
            for value in policy[key]:
                _text(value)
    return tuple(result),policy


def policy_findings(current, policy):
    findings=[]
    threshold=decimal_from_wire(policy["review_threshold"]) if "review_threshold" in policy else None
    margin=decimal_from_wire(policy.get("threshold_margin_pct","5"))/100
    approved={_reference(x) for x in policy.get("approved_suppliers",())}
    related={_reference(x) for x in policy.get("related_parties",())}
    def keys(party):
        return {_reference(v) for v in (party.name or "",*(item.value for item in party.fiscal_ids)) if v} if party else set()
    for row in current:
        invoice=row.invoice
        gross=invoice.declared.gross
        if threshold is not None and gross is not None and threshold*(1-margin)<=gross<threshold:
            findings.append(_finding(Rule.BELOW_THRESHOLD,(invoice,),"threshold",gross,threshold,blocks=False,risk="medium"))
        if invoice.direction==Direction.PURCHASE and approved and keys(invoice.supplier) and not approved.intersection(keys(invoice.supplier)):
            findings.append(_finding(Rule.UNKNOWN_SUPPLIER,(invoice,),"directory","Absent du registre fourni","Fournisseur référencé",blocks=False,risk="medium"))
        if invoice.direction==Direction.SALE and related.intersection(keys(invoice.customer)):
            findings.append(_finding(Rule.RELATED_PARTY,(invoice,),"related","Client dans le registre des parties liées","Vérifier les justificatifs",blocks=False,risk="medium"))
    return tuple(findings)
