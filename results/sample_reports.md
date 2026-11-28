### INC-1000: bad_deploy on `payments`

**Confidence:** 0.83  
**Blast radius:** api-gateway, checkout, edge-proxy

**Evidence**
- ✔ deploy 2.25.5 on payments at t=33
- ✔ ERROR logs on payments: 'NullPointerException in OrderMapper.map (v2.25.5)'

---

### INC-1001: config_change on `profile`

**Confidence:** 0.76  
**Blast radius:** api-gateway, edge-proxy

**Evidence**
- ✔ config flags.yaml on profile at t=36
- ✔ ERROR logs on profile: "invalid value for feature flag 'pricing.mode'"

---

### INC-1002: db_saturation on `redis-cache`

**Confidence:** 0.85  
**Blast radius:** api-gateway, checkout, edge-proxy, pricing, search

**Evidence**
- ✔ cpu_pct shift on redis-cache = +62.10
- ✔ WARN logs on redis-cache: 'connection pool exhausted (max=200)'

