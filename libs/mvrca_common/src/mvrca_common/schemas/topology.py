"""Network topology: domains (vendors), network functions, gNBs and links."""

from __future__ import annotations

from pydantic import BaseModel, Field, model_validator


class DomainSpec(BaseModel):
    name: str
    vendor: str
    description: str = ""


class NfSpec(BaseModel):
    name: str
    nf_type: str = Field(description="3GPP NF type, e.g. AMF, SMF, AUSF")
    domain: str
    replicas: int = Field(ge=1)
    capacity_per_replica: float = Field(gt=0, description="Service units per second")
    base_latency_ms: float = Field(ge=0)
    timeout_ms: float = Field(gt=0, description="SBI/NGAP request timeout")
    base_memory_mb: float = 256.0
    version: str = "1.0.0"
    depends_on: list[str] = Field(
        default_factory=list, description="NFs this NF calls and waits for (SBI)"
    )
    max_inflight: float | None = Field(
        default=None, gt=0, description="Concurrent requests (worker pool) across replicas"
    )
    config: dict[str, str] = Field(
        default_factory=dict, description="Named configuration items, e.g. db_primary"
    )


class GnbSpec(BaseModel):
    name: str
    ue_share: float = Field(gt=0, description="Relative share of the UE population")
    capacity: float = Field(gt=0, description="Signalling units per second")
    base_latency_ms: float = 5.0
    timeout_ms: float = 5000.0


class LinkSpec(BaseModel):
    name: str
    interface: str = Field(description="N2 (NGAP/SCTP) or N3 (GTP-U)")
    gnb: str
    peer: str = Field(description="AMF for N2, UPF for N3")
    domain: str = "transport"
    base_latency_ms: float = 2.0
    loss_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    config: dict[str, str] = Field(
        default_factory=dict, description="Named configuration items, e.g. route revision"
    )


class TopologySpec(BaseModel):
    name: str
    plmn: str = "001-01"
    domains: list[DomainSpec]
    nfs: list[NfSpec]
    gnbs: list[GnbSpec]
    links: list[LinkSpec]

    @model_validator(mode="after")
    def _check_references(self) -> TopologySpec:
        domains = {d.name for d in self.domains}
        for nf in self.nfs:
            if nf.domain not in domains:
                raise ValueError(f"NF {nf.name}: unknown domain {nf.domain}")
        names = [nf.name for nf in self.nfs] + [g.name for g in self.gnbs]
        if len(names) != len(set(names)):
            raise ValueError("duplicate NF/gNB names")
        known = set(names)
        for nf in self.nfs:
            for dep in nf.depends_on:
                if dep not in known:
                    raise ValueError(f"NF {nf.name}: unknown dependency {dep}")
        for link in self.links:
            if link.gnb not in known or link.peer not in known:
                raise ValueError(f"link {link.name}: unknown endpoint")
            if link.domain not in domains:
                raise ValueError(f"link {link.name}: unknown domain {link.domain}")
        return self

    def nf(self, name: str) -> NfSpec:
        for nf in self.nfs:
            if nf.name == name:
                return nf
        raise KeyError(name)

    def vendor_of(self, domain: str) -> str:
        for d in self.domains:
            if d.name == domain:
                return d.vendor
        raise KeyError(domain)
