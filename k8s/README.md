# Kubernetes deployment

This manifest provides Kubernetes service discovery, DNS-based load balancing,
replicas, a gateway, persistent Postgres storage, Redis, and horizontal pod
autoscaling for the catalogue service.

Build and load the five application images into your cluster, replace the
placeholder secrets, then apply:

```bash
kubectl apply -f k8s/secret.example.yaml
kubectl apply -f k8s/base.yaml
kubectl -n shadow-listens get pods
kubectl -n shadow-listens port-forward service/gateway 8080:80
```

For a production cluster, use a managed Postgres/Redis, an external secret
manager, a real Ingress/controller, and an image registry. The included secret
is intentionally a development placeholder.
