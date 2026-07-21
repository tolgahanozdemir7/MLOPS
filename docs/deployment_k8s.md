# Kubernetes Deployment

## Genel Bakış

Bu belge, LLM Log Analyzer sisteminin Kubernetes üzerine Canary Release stratejisiyle nasıl deploy edileceğini açıklar. Tüm gizli bilgiler Kubernetes Secrets veya HashiCorp Vault üzerinden yönetilir.

---

## Ön Gereksinimler

| Araç | Sürüm | Notlar |
|---|---|---|
| Kubernetes | 1.29+ | EKS / GKE / AKS desteklenir |
| Helm | 3.14+ | Chart yönetimi |
| kubectl | 1.29+ | — |
| NVIDIA GPU Operator | 24.x | GPU node'ları için |
| Istio | 1.21+ | Canary traffic splitting |
| cert-manager | 1.14+ | TLS sertifika yönetimi |

---

## Namespace Yapısı

```bash
kubectl create namespace log-analyzer-prod
kubectl create namespace log-analyzer-staging
kubectl create namespace monitoring
```

---

## Secrets Yönetimi

### Güvenlik İlkesi

**Kubernetes manifestlerinde veya Helm values.yaml dosyalarında hiçbir zaman gerçek değer içeren Secret tanımı bulunmamalıdır.** Tüm sırlar aşağıdaki yöntemlerden biriyle yönetilmelidir.

---

### Yöntem 1: HashiCorp Vault + External Secrets Operator (Önerilen)

```yaml
# k8s/secrets/external-secret.yaml

apiVersion: external-secrets.io/v1beta1
kind: ExternalSecret
metadata:
  name: log-analyzer-secrets
  namespace: log-analyzer-prod
spec:
  refreshInterval: 1h
  secretStoreRef:
    name: vault-backend
    kind: ClusterSecretStore
  target:
    name: log-analyzer-secrets    # Oluşturulacak Kubernetes Secret adı
    creationPolicy: Owner
  data:
    - secretKey: LLM_API_KEY
      remoteRef:
        key: secret/log-analyzer/prod
        property: llm_api_key
    - secretKey: ELASTICSEARCH_PASSWORD
      remoteRef:
        key: secret/log-analyzer/prod
        property: elasticsearch_password
    - secretKey: VECTOR_DB_API_KEY
      remoteRef:
        key: secret/log-analyzer/prod
        property: vector_db_api_key
    - secretKey: KAFKA_SASL_PASSWORD
      remoteRef:
        key: secret/log-analyzer/prod
        property: kafka_sasl_password
    - secretKey: SECRET_KEY
      remoteRef:
        key: secret/log-analyzer/prod
        property: app_secret_key
```

Vault'a değerleri yazmak için (yalnızca ilk kurulumda, güvenli ortamda):

```bash
vault kv put secret/log-analyzer/prod \
  llm_api_key="<vault_üzerinden_girilir>" \
  elasticsearch_password="<vault_üzerinden_girilir>" \
  vector_db_api_key="<vault_üzerinden_girilir>" \
  kafka_sasl_password="<vault_üzerinden_girilir>" \
  app_secret_key="<vault_üzerinden_girilir>"
```

---

### Yöntem 2: Kubernetes Secrets (Minimum Gereksinim)

```bash
# Değerleri shell environment'tan alır — komut geçmişine yazmaz
kubectl create secret generic log-analyzer-secrets \
  --namespace=log-analyzer-prod \
  --from-literal=LLM_API_KEY="${LLM_API_KEY}" \
  --from-literal=ELASTICSEARCH_PASSWORD="${ELASTICSEARCH_PASSWORD}" \
  --from-literal=VECTOR_DB_API_KEY="${VECTOR_DB_API_KEY}" \
  --from-literal=KAFKA_SASL_PASSWORD="${KAFKA_SASL_PASSWORD}" \
  --from-literal=SECRET_KEY="${SECRET_KEY}"
```

---

## Ana Uygulama Deployment

### Deployment Manifesti

```yaml
# k8s/deployments/api-deployment.yaml

apiVersion: apps/v1
kind: Deployment
metadata:
  name: log-analyzer-api
  namespace: log-analyzer-prod
  labels:
    app: log-analyzer-api
    version: stable
spec:
  replicas: 3
  selector:
    matchLabels:
      app: log-analyzer-api
      version: stable
  template:
    metadata:
      labels:
        app: log-analyzer-api
        version: stable
    spec:
      serviceAccountName: log-analyzer-sa
      securityContext:
        runAsNonRoot: true
        runAsUser: 1000
        fsGroup: 1000
      containers:
        - name: api
          image: your-registry/log-analyzer-api:${IMAGE_TAG}
          ports:
            - containerPort: 8000
          env:
            - name: APP_ENV
              value: "production"
            - name: LLM_API_KEY
              valueFrom:
                secretKeyRef:
                  name: log-analyzer-secrets
                  key: LLM_API_KEY
            - name: ELASTICSEARCH_PASSWORD
              valueFrom:
                secretKeyRef:
                  name: log-analyzer-secrets
                  key: ELASTICSEARCH_PASSWORD
            - name: KAFKA_BOOTSTRAP_SERVERS
              valueFrom:
                configMapKeyRef:
                  name: log-analyzer-config
                  key: KAFKA_BOOTSTRAP_SERVERS
          livenessProbe:
            httpGet:
              path: /health
              port: 8000
            initialDelaySeconds: 30
            periodSeconds: 10
            failureThreshold: 3
          readinessProbe:
            httpGet:
              path: /health
              port: 8000
            initialDelaySeconds: 15
            periodSeconds: 5
          resources:
            requests:
              cpu: "500m"
              memory: "1Gi"
            limits:
              cpu: "2"
              memory: "4Gi"
          securityContext:
            allowPrivilegeEscalation: false
            readOnlyRootFilesystem: true
            capabilities:
              drop: ["ALL"]
      topologySpreadConstraints:
        - maxSkew: 1
          topologyKey: kubernetes.io/hostname
          whenUnsatisfiable: DoNotSchedule
          labelSelector:
            matchLabels:
              app: log-analyzer-api
```

---

## Canary Release Stratejisi

Canary deployment, yeni versiyonu tüm trafiği değiştirmeden küçük bir yüzdeye sunarak risk azaltır.

```mermaid
flowchart LR
    IG[Ingress / Istio Gateway] -->|%95 traffic| SV[Stable\nv1.2.0\n3 replika]
    IG -->|%5 traffic| CV[Canary\nv1.3.0\n1 replika]
    CV -->|Metrik OK?| PM[Production'a Terfi\n%100 traffic]
    CV -->|Hata artışı?| RB[Rollback\n%0 canary]
```

### Adım 1 — Canary Deployment

```yaml
# k8s/deployments/api-canary-deployment.yaml

apiVersion: apps/v1
kind: Deployment
metadata:
  name: log-analyzer-api-canary
  namespace: log-analyzer-prod
  labels:
    app: log-analyzer-api
    version: canary
spec:
  replicas: 1
  selector:
    matchLabels:
      app: log-analyzer-api
      version: canary
  template:
    metadata:
      labels:
        app: log-analyzer-api
        version: canary
    spec:
      containers:
        - name: api
          image: your-registry/log-analyzer-api:${CANARY_IMAGE_TAG}
          # ... (stable ile aynı konfigürasyon)
```

### Adım 2 — Istio VirtualService ile Traffic Splitting

```yaml
# k8s/istio/virtual-service.yaml

apiVersion: networking.istio.io/v1alpha3
kind: VirtualService
metadata:
  name: log-analyzer-api-vs
  namespace: log-analyzer-prod
spec:
  hosts:
    - log-analyzer-api
  http:
    - route:
        - destination:
            host: log-analyzer-api
            subset: stable
          weight: 95
        - destination:
            host: log-analyzer-api
            subset: canary
          weight: 5
---
apiVersion: networking.istio.io/v1alpha3
kind: DestinationRule
metadata:
  name: log-analyzer-api-dr
  namespace: log-analyzer-prod
spec:
  host: log-analyzer-api
  subsets:
    - name: stable
      labels:
        version: stable
    - name: canary
      labels:
        version: canary
```

### Adım 3 — Terfi veya Rollback

```bash
# Canary başarılıysa — %100'e çıkar
kubectl patch virtualservice log-analyzer-api-vs \
  --type=json \
  -p='[{"op":"replace","path":"/spec/http/0/route/0/weight","value":0},
       {"op":"replace","path":"/spec/http/0/route/1/weight","value":100}]'

# Stable deployment'ı güncelle ve canary'i sil
kubectl set image deployment/log-analyzer-api api=your-registry/log-analyzer-api:${CANARY_IMAGE_TAG}
kubectl delete deployment log-analyzer-api-canary

# Sorun varsa — canary'i hemen kaldır (rollback)
kubectl patch virtualservice log-analyzer-api-vs \
  --type=json \
  -p='[{"op":"replace","path":"/spec/http/0/route/0/weight","value":100},
       {"op":"replace","path":"/spec/http/0/route/1/weight","value":0}]'
kubectl delete deployment log-analyzer-api-canary
```

---

## Triton Deployment (GPU Node)

```yaml
# k8s/deployments/triton-deployment.yaml

apiVersion: apps/v1
kind: Deployment
metadata:
  name: triton-server
  namespace: log-analyzer-prod
spec:
  replicas: 1
  selector:
    matchLabels:
      app: triton-server
  template:
    metadata:
      labels:
        app: triton-server
    spec:
      nodeSelector:
        accelerator: nvidia-gpu     # GPU node'larına pinle
      containers:
        - name: triton
          image: nvcr.io/nvidia/tritonserver:24.05-py3
          args:
            - tritonserver
            - --model-repository=/models
            - --strict-model-config=true
          ports:
            - name: http
              containerPort: 8000
            - name: grpc
              containerPort: 8001
            - name: metrics
              containerPort: 8002
          resources:
            limits:
              nvidia.com/gpu: 1
              memory: "16Gi"
            requests:
              cpu: "4"
              memory: "8Gi"
          volumeMounts:
            - name: model-repo
              mountPath: /models
              readOnly: true
      volumes:
        - name: model-repo
          persistentVolumeClaim:
            claimName: triton-model-pvc
```

> **Not:** Triton servisi `ClusterIP` tipinde olmalıdır. LoadBalancer veya NodePort ile internete açılmamalıdır.

---

## HorizontalPodAutoscaler

```yaml
# k8s/hpa/api-hpa.yaml

apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata:
  name: log-analyzer-api-hpa
  namespace: log-analyzer-prod
spec:
  scaleTargetRef:
    apiVersion: apps/v1
    kind: Deployment
    name: log-analyzer-api
  minReplicas: 3
  maxReplicas: 20
  metrics:
    - type: Resource
      resource:
        name: cpu
        target:
          type: Utilization
          averageUtilization: 70
    - type: Resource
      resource:
        name: memory
        target:
          type: Utilization
          averageUtilization: 80
```

---

## Network Policies

```yaml
# k8s/network-policies/api-netpol.yaml

apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata:
  name: log-analyzer-api-netpol
  namespace: log-analyzer-prod
spec:
  podSelector:
    matchLabels:
      app: log-analyzer-api
  policyTypes:
    - Ingress
    - Egress
  ingress:
    - from:
        - namespaceSelector:
            matchLabels:
              name: ingress-nginx
      ports:
        - port: 8000
  egress:
    - to:
        - podSelector:
            matchLabels:
              app: triton-server
      ports:
        - port: 8000
        - port: 8001
    - to:
        - podSelector:
            matchLabels:
              app: kafka
      ports:
        - port: 9092
```

---

## Deployment Kontrol Listesi

Deployment öncesinde aşağıdaki adımları doğrulayın:

- [ ] Tüm secretlar Vault / Kubernetes Secrets üzerinden sağlandı
- [ ] Manifesto dosyalarında plain-text gizli bilgi yok
- [ ] Container image'ları imzalandı ve vulnerability scan yapıldı
- [ ] `readOnlyRootFilesystem: true` tüm containerlarda aktif
- [ ] Resource limits tanımlandı
- [ ] Network policies uygulandı
- [ ] Liveness / readiness probe'lar test edildi
- [ ] Canary metrik alarmları Grafana'da kuruldu

---

## İlgili Belgeler

- [Architecture](./architecture.md)
- [Model Serving (Triton)](./model_serving.md)
- [MLOps & Drift Monitoring](./mlops_drift.md)
- [API Reference](./api_reference.md)
