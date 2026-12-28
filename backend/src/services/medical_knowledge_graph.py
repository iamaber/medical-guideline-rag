"""Small hand-curated drug-interaction knowledge graph backed by NetworkX."""

import logging
from typing import Dict, List, Optional, Tuple

import networkx as nx

logger = logging.getLogger(__name__)

_DRUG_CLASSES: Dict[str, List[str]] = {
    "aspirin": ["antiplatelet", "analgesic", "anti-inflammatory"],
    "metformin": ["antidiabetic", "biguanide"],
    "lisinopril": ["ace_inhibitor", "antihypertensive"],
    "atorvastatin": ["statin", "lipid_lowering"],
    "simvastatin": ["statin", "lipid_lowering"],
    "levothyroxine": ["thyroid_hormone", "hormone_replacement"],
    "metoprolol": ["beta_blocker", "antihypertensive"],
    "amlodipine": ["calcium_channel_blocker", "antihypertensive"],
    "omeprazole": ["proton_pump_inhibitor", "acid_reducer"],
    "warfarin": ["anticoagulant", "blood_thinner"],
    "insulin": ["antidiabetic", "hormone"],
}

_DRUG_INTERACTIONS: Dict[Tuple[str, str], Dict[str, str]] = {
    ("warfarin", "aspirin"): {
        "severity": "major",
        "risk": "bleeding",
        "category": "pharmacodynamic",
        "description": (
            "Additive bleeding risk from combined anticoagulant and antiplatelet effects."
        ),
        "mechanism": (
            "Aspirin irreversibly inhibits platelet COX-1 while warfarin suppresses "
            "vitamin K-dependent clotting factors."
        ),
        "clinical_significance": (
            "Substantially raises the risk of gastrointestinal and intracranial haemorrhage."
        ),
        "management_strategy": (
            "Avoid unless clearly indicated; if combined, use the lowest effective "
            "aspirin dose and monitor INR closely."
        ),
    },
    ("warfarin", "omeprazole"): {
        "severity": "moderate",
        "risk": "altered_anticoagulation",
        "category": "pharmacokinetic",
        "description": "Omeprazole can increase warfarin exposure and prolong the INR.",
        "mechanism": "Inhibition of CYP2C19 reduces warfarin metabolism.",
        "clinical_significance": (
            "May require warfarin dose reduction to avoid over-anticoagulation."
        ),
        "management_strategy": (
            "Check INR 3-5 days after starting or stopping omeprazole and adjust the warfarin dose."
        ),
    },
    ("metformin", "insulin"): {
        "severity": "minor",
        "risk": "hypoglycemia",
        "category": "pharmacodynamic",
        "description": "Combined glucose-lowering effects increase the risk of hypoglycaemia.",
        "mechanism": (
            "Metformin improves insulin sensitivity while exogenous insulin "
            "directly lowers blood glucose."
        ),
        "clinical_significance": (
            "Hypoglycaemia risk rises with tight glycaemic targets or missed meals."
        ),
        "management_strategy": (
            "Educate on hypoglycaemia symptoms and monitor blood glucose during dose changes."
        ),
    },
    ("lisinopril", "metoprolol"): {
        "severity": "minor",
        "risk": "hypotension",
        "category": "pharmacodynamic",
        "description": "Additive blood-pressure lowering can cause symptomatic hypotension.",
        "mechanism": (
            "ACE inhibition and beta-blockade both reduce sympathetic and renin-angiotensin tone."
        ),
        "clinical_significance": (
            "Usually manageable; first-dose hypotension is the main concern."
        ),
        "management_strategy": (
            "Monitor blood pressure after initiation and titrate doses gradually."
        ),
    },
    ("simvastatin", "amlodipine"): {
        "severity": "moderate",
        "risk": "muscle_toxicity",
        "category": "pharmacokinetic",
        "description": "Amlodipine raises simvastatin exposure, increasing myopathy risk.",
        "mechanism": (
            "Amlodipine inhibits CYP3A4-mediated simvastatin metabolism; "
            "amlodipine 10 mg raised simvastatin 80 mg exposure by 77%."
        ),
        "clinical_significance": (
            "Higher statin exposure can precipitate myalgia or, rarely, rhabdomyolysis."
        ),
        "management_strategy": (
            "Do not exceed simvastatin 20 mg daily with amlodipine and counsel on muscle symptoms."
        ),
    },
}

_THERAPEUTIC_INDICATIONS: Dict[str, List[str]] = {
    "aspirin": ["cardiovascular_disease", "pain", "inflammation", "stroke_prevention"],
    "metformin": ["type2_diabetes", "prediabetes", "pcos"],
    "lisinopril": ["hypertension", "heart_failure", "diabetic_nephropathy"],
    "atorvastatin": ["hyperlipidemia", "cardiovascular_disease", "stroke_prevention"],
    "simvastatin": ["hyperlipidemia", "cardiovascular_disease", "stroke_prevention"],
    "levothyroxine": ["hypothyroidism", "thyroid_cancer"],
    "metoprolol": ["hypertension", "heart_failure", "angina", "arrhythmia"],
    "amlodipine": ["hypertension", "angina"],
    "omeprazole": ["gerd", "peptic_ulcer", "acid_reflux"],
    "warfarin": ["atrial_fibrillation", "deep_vein_thrombosis", "pulmonary_embolism"],
    "insulin": ["type1_diabetes", "type2_diabetes"],
}


class MedicalKnowledgeGraph:
    """In-memory ontology of known drug classes, indications, and interaction pairs."""

    def __init__(self) -> None:
        self.graph = nx.Graph()
        self.drug_interactions: Dict[Tuple[str, str], Dict[str, str]] = {}
        self.therapeutic_classes = _DRUG_CLASSES
        self.indication_mappings = _THERAPEUTIC_INDICATIONS
        self._build_graph()

    def _build_graph(self) -> None:
        for drug, classes in _DRUG_CLASSES.items():
            self.graph.add_node(drug, type="drug")
            for drug_class in classes:
                self.graph.add_node(drug_class, type="drug_class")
                self.graph.add_edge(drug, drug_class, relationship="belongs_to_class")

        for (drug1, drug2), data in _DRUG_INTERACTIONS.items():
            if self.graph.has_node(drug1) and self.graph.has_node(drug2):
                self.graph.add_edge(
                    drug1,
                    drug2,
                    relationship="interacts_with",
                    severity=data["severity"],
                    risk=data["risk"],
                )
            key = (drug1, drug2) if drug1 <= drug2 else (drug2, drug1)
            self.drug_interactions[key] = data

        for drug, conditions in _THERAPEUTIC_INDICATIONS.items():
            for condition in conditions:
                self.graph.add_node(condition, type="condition")
                if self.graph.has_node(drug):
                    self.graph.add_edge(drug, condition, relationship="treats")

        logger.info(
            "Loaded medical knowledge graph with %s nodes and %s edges",
            self.graph.number_of_nodes(),
            self.graph.number_of_edges(),
        )

    def analyze_drug_interactions(self, medications: List[str]) -> List[Dict[str, str]]:
        """Return known pairwise interactions among ``medications``."""
        lowered = [med.lower() for med in medications]
        interactions: List[Dict[str, str]] = []
        for i, med1 in enumerate(lowered):
            for med2 in lowered[i + 1 :]:
                match = self.get_drug_interaction(med1, med2)
                if match:
                    interactions.append({"drug1": med1, "drug2": med2, **match})
        return interactions

    def get_drug_interaction(self, med1: str, med2: str) -> Optional[Dict[str, str]]:
        a, b = med1.lower(), med2.lower()
        return self.drug_interactions.get((a, b) if a <= b else (b, a))

    def get_stats(self) -> Dict[str, int]:
        def _count(kind: str) -> int:
            return sum(1 for _, data in self.graph.nodes(data=True) if data.get("type") == kind)

        return {
            "total_nodes": self.graph.number_of_nodes(),
            "total_edges": self.graph.number_of_edges(),
            "drug_nodes": _count("drug"),
            "condition_nodes": _count("condition"),
            "drug_class_nodes": _count("drug_class"),
            "known_interactions": len(self.drug_interactions),
            "therapeutic_mappings": len(self.indication_mappings),
        }
