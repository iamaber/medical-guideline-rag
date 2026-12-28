"""FastAPI application for the Medical Guideline RAG API and static UI."""

import asyncio
import html
import ipaddress
import logging
import os
import re
import secrets
from collections import defaultdict
from contextlib import asynccontextmanager
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from time import monotonic
from typing import Any, Dict, List, Optional

import uvicorn
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from config.settings import Paths, get_settings
from src.models.schemas import (
    DrugInteractionRequest,
    DrugSearchResult,
    HealthResponse,
    MedicationInfo,
    UserInput,
    active_ingredients,
)
from src.services.container import ServiceContainer, get_services
from src.services.jina_scraper import MedexPage
from src.utils.api_utils import ServiceError, ensure_service, handle_api_errors
from src.utils.ttl_cache import TTLCache

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger(__name__)

services: Optional[ServiceContainer] = None
startup_errors: List[str] = []
advice_cache: TTLCache[dict] = TTLCache(max_entries=256, ttl_seconds=24 * 60 * 60)

_rate_limit_buckets: Dict[str, List[float]] = defaultdict(list)
_RATE_LIMIT_WINDOW_SECONDS = 60
_RATE_LIMIT_MAX_TRACKED_CLIENTS = 1024
_IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

_INTERACTION_KEYWORDS = (
    "drug interaction",
    "contraindicated",
    "caution",
    "avoid",
    "concurrent use",
    "may increase",
    "may decrease",
)

_FALLBACK_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head><meta charset="UTF-8"><title>Medication Guidance</title></head>
<body>
    <div class="container">
        <h1>Medication Guidance Report</h1>
        <div id="content">{{ content }}</div>
        <div class="footer"><p>Generated on {{ timestamp }}</p></div>
    </div>
</body>
</html>"""


def _get_services() -> ServiceContainer:
    if services is None:
        raise ServiceError("Services not initialized", status_code=503)
    return services


@asynccontextmanager
async def lifespan(_app: FastAPI):
    """Initialize services on startup; record failures so ``/health`` stays honest."""
    global services
    logger.info("Starting up Medical Advisor API...")
    try:
        services = get_services()
        services.drug_lookup()
        services.jina_scraper()
        services.vector_search()
        services.llm_client()
        services.knowledge_graph()
        startup_errors.clear()
        logger.info("Medical Advisor API startup completed successfully")
    except Exception as exc:
        startup_errors.append(str(exc))
        logger.error("Failed to initialize services: %s", exc, exc_info=True)
    yield
    logger.info("Shutting down Medical Advisor API...")


app = FastAPI(
    title="Medical Guideline RAG API",
    description="AI-powered medication advisor using Retrieval-Augmented Generation",
    version="1.0.0",
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip() for origin in get_settings().cors_allow_origins.split(",") if origin.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-API-Key"],
)


class _ForceStreamedFiles:
    """Disable ``http.response.pathsend`` so Starlette's ``GZipMiddleware`` compresses files."""

    def __init__(self, application: Any) -> None:
        self.application = application

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        extensions = scope.get("extensions")
        if scope["type"] == "http" and extensions and "http.response.pathsend" in extensions:
            scope["extensions"] = {
                k: v for k, v in extensions.items() if k != "http.response.pathsend"
            }
        await self.application(scope, receive, send)


def _add_delivery_middleware(application: FastAPI) -> None:
    """Compress responses and mark content-hashed ``/_next/static`` bundles immutable."""
    application.add_middleware(GZipMiddleware, minimum_size=1024)
    application.add_middleware(_ForceStreamedFiles)

    @application.middleware("http")
    async def _cache_frontend_assets(request: Request, call_next):
        response = await call_next(request)
        if request.url.path.startswith("/_next/static/"):
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return response


_add_delivery_middleware(app)


@lru_cache(maxsize=8)
def _parse_trusted_proxies(trusted_proxies: str) -> tuple[_IPNetwork, ...]:
    return tuple(
        ipaddress.ip_network(entry.strip(), strict=False)
        for entry in trusted_proxies.split(",")
        if entry.strip()
    )


def _is_trusted_proxy(host: str, networks: tuple[_IPNetwork, ...]) -> bool:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(address in network for network in networks)


def _client_key(request: Request, trusted_proxies: str) -> str:
    """Return the rate-limit client key, reading ``X-Forwarded-For`` right-to-left if trusted."""
    peer = request.client.host if request.client else "unknown"
    networks = _parse_trusted_proxies(trusted_proxies)
    if not networks or not _is_trusted_proxy(peer, networks):
        return peer

    forwarded = request.headers.get("x-forwarded-for", "")
    for hop in reversed([part.strip() for part in forwarded.split(",") if part.strip()]):
        if not _is_trusted_proxy(hop, networks):
            return hop
    return peer


def _enforce_access(request: Request) -> None:
    """Enforce optional ``X-API-Key`` and per-client sliding-window rate limiting."""
    settings = get_settings()
    if settings.api_key is not None:
        provided = request.headers.get("x-api-key", "")
        if not secrets.compare_digest(provided, settings.api_key.get_secret_value()):
            raise HTTPException(status_code=401, detail="Invalid or missing API key")

    client = _client_key(request, settings.trusted_proxies)
    now = monotonic()
    window_start = now - _RATE_LIMIT_WINDOW_SECONDS

    recent = [stamp for stamp in _rate_limit_buckets[client] if stamp > window_start]
    if len(recent) >= settings.rate_limit_per_minute:
        _rate_limit_buckets[client] = recent
        raise HTTPException(
            status_code=429,
            detail=f"Rate limit exceeded: {settings.rate_limit_per_minute} requests per minute",
        )

    recent.append(now)
    _rate_limit_buckets[client] = recent

    if len(_rate_limit_buckets) > _RATE_LIMIT_MAX_TRACKED_CLIENTS:
        stale = [
            key
            for key, stamps in _rate_limit_buckets.items()
            if not stamps or stamps[-1] <= window_start
        ]
        for key in stale:
            del _rate_limit_buckets[key]


def _reset_rate_limit() -> None:
    _rate_limit_buckets.clear()


@app.exception_handler(Exception)
async def global_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    logger.error("Global exception: %s", exc, exc_info=True)
    return JSONResponse(status_code=500, content={"detail": "Internal server error occurred"})


@app.get("/api", response_model=dict)
async def api_info() -> dict:
    """Return API metadata independently of the optional static frontend."""
    return {
        "message": "Medical Guideline RAG API",
        "status": "operational",
        "version": "1.0.0",
        "docs_url": "/docs",
        "timestamp": datetime.now().isoformat(),
    }


@app.get("/health", response_model=HealthResponse)
@handle_api_errors
async def health_check() -> HealthResponse:
    """Report overall API health (healthy, degraded, or unhealthy) and missing config."""
    if services is None:
        return HealthResponse(
            status="unhealthy",
            services="unavailable",
            timestamp=datetime.now().isoformat(),
            services_detail={},
            missing_configuration=[],
        )

    services_status = services.get_health_status()
    missing_configuration = services.llm_client().missing_configuration()
    if startup_errors:
        status = "unhealthy"
    elif not services_status or not all(services_status.values()) or missing_configuration:
        status = "degraded"
    else:
        status = "healthy"

    return HealthResponse(
        status=status,
        services="operational",
        timestamp=datetime.now().isoformat(),
        services_detail=services_status,
        missing_configuration=missing_configuration,
    )


@app.get("/search_drugs", response_model=DrugSearchResult)
@handle_api_errors
async def search_drugs(
    query: str = Query(..., min_length=2), limit: int = Query(10, ge=1, le=50)
) -> DrugSearchResult:
    """Search for matching drug brand names in the local MedEx index."""
    drug_lookup = _get_services().drug_lookup()
    ensure_service(drug_lookup, "Drug lookup")
    return DrugSearchResult(query=query, results=drug_lookup.search_drugs(query.strip(), limit))


@app.get("/drug_info/{drug_name}")
@handle_api_errors
async def get_drug_info(drug_name: str) -> dict:
    """Look up the MedEx URL for a specific drug brand name."""
    drug_lookup = _get_services().drug_lookup()
    ensure_service(drug_lookup, "Drug lookup")
    url = drug_lookup.find_drug_url(drug_name)
    if not url:
        raise HTTPException(status_code=404, detail=f"Drug '{drug_name}' not found in database")
    return {"drug_name": drug_name, "url": url, "found": True}


@app.post("/advise", response_model=dict, dependencies=[Depends(_enforce_access)])
@handle_api_errors
async def get_medication_advice(user_input: UserInput) -> dict:
    """Generate cited medication advice for a patient regimen."""
    if len(user_input.meds) != len(user_input.schedule):
        raise HTTPException(
            status_code=400, detail="Number of medications must match number of schedules"
        )

    cache_key = user_input.model_dump_json()
    cached = advice_cache.get(cache_key)
    if cached is not None:
        return cached

    svc = _get_services()
    if not svc.all_available():
        raise ServiceError("One or more required services are not available")

    try:
        async with asyncio.timeout(get_settings().advise_timeout_seconds):
            medications, medex_contexts, interaction_warnings = await _process_medications(
                user_input.meds, user_input.schedule, svc
            )
            ingredients = [ing for med in medications for ing in med.active_ingredients]
            drug_interactions = svc.knowledge_graph().analyze_drug_interactions(ingredients)
            pubmed_context = await run_in_threadpool(
                _search_medical_literature, medications, ingredients, user_input, svc
            )
            advice, advice_source = await _generate_advice(
                medications, user_input, drug_interactions, pubmed_context, medex_contexts, svc
            )
    except TimeoutError:
        logger.error("Advice request exceeded %s seconds", get_settings().advise_timeout_seconds)
        raise HTTPException(status_code=504, detail="Request timed out while generating advice")

    response = _build_response(
        advice,
        advice_source,
        medications,
        drug_interactions,
        interaction_warnings,
        pubmed_context,
        user_input,
        svc,
    )
    if advice_source == "llm":
        advice_cache.put(cache_key, response)
    return response


@app.post("/advise/html", dependencies=[Depends(_enforce_access)])
@handle_api_errors
async def get_medication_advice_html(user_input: UserInput) -> HTMLResponse:
    """Generate medication advice formatted as a sanitized HTML report."""
    advice_response = await get_medication_advice(user_input)
    return HTMLResponse(
        content=_render_html_advice(advice_response["advice"]),
        headers={
            "Content-Security-Policy": (
                "default-src 'none'; style-src 'unsafe-inline'; img-src data:"
            ),
            "X-Content-Type-Options": "nosniff",
        },
    )


@app.post("/drug_interactions", dependencies=[Depends(_enforce_access)])
@handle_api_errors
async def check_drug_interactions(request_data: DrugInteractionRequest) -> dict:
    """Check known pairwise interactions between the active ingredients of each medication."""
    patient_info = (
        request_data.patient_info.model_dump(exclude_none=True) if request_data.patient_info else {}
    )
    svc = _get_services()
    lookups = await asyncio.gather(*(_fetch_medex(name, svc) for name in request_data.medications))

    checked = []
    labels: Dict[str, str] = {}
    for name, (url, page) in zip(request_data.medications, lookups):
        generic_name = page.generic_name if page else None
        ingredients = active_ingredients(generic_name or name)
        checked.append(
            {
                "name": name,
                "generic_name": generic_name,
                "found_in_database": url is not None,
                "ingredients": ingredients,
            }
        )
        for ingredient in ingredients:
            label = name if name.lower() == ingredient else f"{name} ({ingredient})"
            labels.setdefault(ingredient, label)

    knowledge_graph = svc.knowledge_graph()
    interactions = knowledge_graph.analyze_drug_interactions(list(labels))
    enhanced = [
        {
            **_enhance_interaction(item, patient_info),
            "medications": [labels[item["drug1"]], labels[item["drug2"]]],
        }
        for item in interactions
    ]
    return {
        "data": enhanced,
        "checked": checked,
        "known_interactions": knowledge_graph.get_stats()["known_interactions"],
    }


@app.get("/stats")
@handle_api_errors
async def get_system_stats() -> dict:
    """Return index, drug database, knowledge graph, and LLM configuration statistics."""
    svc = _get_services()
    service_stats: Dict[str, Any] = {}
    if svc.is_available("drug_lookup"):
        service_stats["drug_database"] = {
            "total_drugs": len(svc.drug_lookup().drug_db),
            "status": "operational",
        }
    if svc.is_available("vector_search"):
        service_stats["vector_search"] = svc.vector_search().get_stats()
    if svc.is_available("llm_client"):
        service_stats["llm_client"] = svc.llm_client().get_model_info()
    if svc.is_available("knowledge_graph"):
        service_stats["knowledge_graph"] = svc.knowledge_graph().get_stats()

    return {
        "timestamp": datetime.now().isoformat(),
        "api_version": "1.0.0",
        "services": service_stats,
    }


async def _fetch_medex(
    med_name: str, svc: ServiceContainer
) -> tuple[Optional[str], Optional[MedexPage]]:
    url = svc.drug_lookup().find_drug_url(med_name)
    if not url:
        return None, None
    return url, await run_in_threadpool(svc.jina_scraper().scrape_medex_page, url)


async def _process_medications(
    meds: List[str], schedules: List[str], svc: ServiceContainer
) -> tuple[List[MedicationInfo], List[str], List[str]]:
    fetched = await asyncio.gather(*(_fetch_medex(name, svc) for name in meds))
    medications: List[MedicationInfo] = []
    medex_contexts: List[str] = []
    warnings: List[str] = []

    for med_name, schedule, (url, page) in zip(meds, schedules, fetched):
        if page and page.text:
            medex_contexts.append(page.text)
            warnings.extend(
                line.strip()
                for line in page.text.split("\n")
                if any(kw in line.lower() for kw in _INTERACTION_KEYWORDS)
            )
        medications.append(
            MedicationInfo(
                name=med_name,
                generic_name=page.generic_name if page else None,
                url=url,
                medex_data=page.text if page else None,
                schedule=schedule,
            )
        )
    return medications, medex_contexts, warnings


def _search_medical_literature(
    medications: List[MedicationInfo],
    ingredients: List[str],
    user_input: UserInput,
    svc: ServiceContainer,
) -> List[Dict[str, Any]]:
    names = [med.generic_name or med.name for med in medications]
    regimen = "combination therapy" if len(names) > 1 else "monotherapy safety monitoring"
    query = " ".join([*names, *(user_input.conditions or []), regimen])
    return svc.vector_search().enhanced_medical_search(
        query=query,
        medications=ingredients,
        patient_info={"age": user_input.age, "gender": user_input.gender.value},
        k=5,
    )


async def _generate_advice(
    medications: List[MedicationInfo],
    user_input: UserInput,
    drug_interactions: List[Dict],
    pubmed_context: List[Dict],
    medex_contexts: List[str],
    svc: ServiceContainer,
) -> tuple[str, str]:
    llm_client = svc.llm_client()
    if not llm_client.is_available:
        return llm_client.fallback_advice, "fallback"

    patient_info = {
        "age": user_input.age,
        "gender": user_input.gender.value,
        "medical_conditions": user_input.conditions or [],
        "drug_interactions": drug_interactions,
        "medication_count": len(medications),
        "regimen_type": "combination_therapy" if len(medications) > 1 else "monotherapy",
    }
    generation = await llm_client.generate_medication_advice(
        medications=[med.model_dump() for med in medications],
        patient_info=patient_info,
        pubmed_context=pubmed_context,
        medex_context=medex_contexts,
    )
    return generation.text, "llm" if generation.from_llm else "fallback"


def _context_source_url(doc: Dict[str, Any]) -> Optional[str]:
    url = doc.get("url") or doc.get("source")
    return url if isinstance(url, str) and url.startswith(("https://", "http://")) else None


def _build_response(
    advice: str,
    advice_source: str,
    medications: List[MedicationInfo],
    drug_interactions: List[Dict],
    interaction_warnings: List[str],
    pubmed_context: List[Dict],
    user_input: UserInput,
    svc: ServiceContainer,
) -> dict:
    return {
        "advice": advice,
        "advice_source": advice_source,
        "missing_configuration": svc.llm_client().missing_configuration(),
        "medications_processed": len(medications),
        "medications_found": sum(1 for m in medications if m.url),
        "successful_scrapes": sum(1 for m in medications if m.medex_data),
        "pubmed_articles": len(pubmed_context),
        "context_sources": [
            {
                "title": doc.get("title", f"Medical Research Article {i + 1}"),
                "source": doc.get("source", "Medical Literature"),
                "url": _context_source_url(doc),
                "section_type": doc.get("section_type", "general"),
                "publication_year": doc.get("publication_year", ""),
            }
            for i, doc in enumerate(pubmed_context[:5])
        ],
        "drug_interactions_found": len(drug_interactions),
        "interaction_warnings": len(interaction_warnings),
        "processing_time": "Generated successfully",
        "patient_age": user_input.age,
        "patient_gender": user_input.gender.value,
        "medications_detail": [
            {
                "name": med.name,
                "schedule": med.schedule,
                "found_in_database": med.url is not None,
                "has_detailed_info": med.medex_data is not None,
            }
            for med in medications
        ],
        "advice_format": "structured_with_table",
    }


def _render_html_advice(markdown_text: str) -> str:
    template_path = Paths.TEMPLATES_DIR / "medication_advice.html"
    try:
        template = template_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        logger.warning("Template not found at %s, using inline template", template_path)
        template = _FALLBACK_HTML_TEMPLATE

    content = _convert_markdown_to_html_content(markdown_text)
    timestamp = html.escape(datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    return template.replace("{{ content }}", content).replace("{{ timestamp }}", timestamp)


def _convert_markdown_to_html_content(markdown_text: str) -> str:
    """Escape HTML first, then expand the safe markdown subset used in advice reports."""
    content = html.escape(markdown_text)
    content = re.sub(r"^## (.+)$", r"<h2>\1</h2>", content, flags=re.MULTILINE)
    content = re.sub(r"^### (.+)$", r"<h3>\1</h3>", content, flags=re.MULTILINE)
    content = re.sub(r"^[•-] (.+)$", r"<li>\1</li>", content, flags=re.MULTILINE)
    content = re.sub(r"(<li>.*</li>(?:\s*<li>.*</li>)*)", r"<ul>\1</ul>", content, flags=re.DOTALL)
    content = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", content)
    content = re.sub(r"\*(.+?)\*", r"<em>\1</em>", content)

    formatted: List[str] = []
    for block in content.split("\n\n"):
        block = block.strip()
        if not block or block.startswith("<"):
            formatted.append(block)
        elif "|" in block and ("DON'T" in block or "DO" in block):
            formatted.append(_convert_table(block))
        else:
            formatted.append(f"<p>{block}</p>")

    rendered = "\n".join(formatted)
    rendered = re.sub(r"<p>(<h[1-6]>.*</h[1-6]>)</p>", r"\1", rendered)
    return re.sub(r"<p>(<ul>.*</ul>)</p>", r"\1", rendered, flags=re.DOTALL)


def _convert_table(block: str) -> str:
    lines = block.split("\n")
    if len(lines) < 3:
        return f"<p>{block}</p>"

    headers = "".join(f"<th>{cell.strip()}</th>" for cell in lines[0].split("|")[1:-1])
    rows = [f"<tr>{headers}</tr>"]
    for line in lines[2:]:
        if line.strip():
            cells = "".join(
                f'<td class="{"dont-column" if i == 0 else "do-column"}">{cell.strip()}</td>'
                for i, cell in enumerate(line.split("|")[1:-1])
            )
            rows.append(f"<tr>{cells}</tr>")
    return '<table class="dos-donts-table">\n' + "\n".join(rows) + "\n</table>"


def _enhance_interaction(interaction: Dict, patient_info: Dict) -> Dict:
    risk_factors: List[str] = []
    monitoring: List[str] = []
    age = patient_info.get("age")

    if age is not None and age > 65:
        risk_factors.append("Elderly patients - increased sensitivity to drug effects")
        monitoring.append("Renal function monitoring recommended")
    elif age is not None and age < 18:
        risk_factors.append("Pediatric patient - dosing considerations apply")
        monitoring.append("Pediatric-specific monitoring parameters")

    condition_rules = (
        (
            ("kidney", "renal"),
            "Renal impairment - dose adjustment may be required",
            ["Serum creatinine", "BUN", "eGFR"],
        ),
        (
            ("heart", "cardiac"),
            "Heart disease - monitor cardiac function",
            ["BNP or NT-proBNP levels"],
        ),
        (
            ("liver", "hepatic"),
            "Liver impairment - monitor liver enzymes",
            ["ALT", "AST", "Bilirubin"],
        ),
    )
    for condition in patient_info.get("medical_conditions", []):
        lowered = condition.lower()
        for keywords, risk, monitors in condition_rules:
            if any(keyword in lowered for keyword in keywords):
                risk_factors.append(risk)
                monitoring.extend(monitors)
                break

    return {
        "medications": [interaction.get("drug1"), interaction.get("drug2")],
        "severity": interaction.get("severity", "unknown"),
        "category": interaction.get("category", "unknown"),
        "description": interaction.get("description", ""),
        "mechanism": interaction.get("mechanism", ""),
        "clinical_significance": interaction.get("clinical_significance", ""),
        "risk_factors": risk_factors,
        "monitoring_required": monitoring,
        "management_strategy": interaction.get(
            "management_strategy", "Consult healthcare provider"
        ),
    }


def _mount_frontend(application: FastAPI, directory: Path) -> None:
    if directory.is_dir():
        application.mount("/", StaticFiles(directory=directory, html=True), name="frontend")
    else:
        application.add_api_route("/", api_info, response_model=dict, include_in_schema=False)


_mount_frontend(app, Path(os.environ.get("FRONTEND_DIST", Paths.BASE_DIR / "static")))


if __name__ == "__main__":
    settings = get_settings()
    uvicorn.run(
        "app.main:app",
        host="0.0.0.0",
        port=settings.api_port,
        reload=True,
        log_level=settings.log_level.lower(),
    )
