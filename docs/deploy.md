# Deployment

In this document, it will be shared some steps to deploy the services using sugar + swarm.

## 1) Setup

Ensure that you have sugar +1.19.0 installed. Otherwise, install it:

```bash
./scripts/install-dev.sh
```

## 2) Init Swarm (local single-node)

```bash
sugar swarm init -- --advertise-addr 127.0.0.1
# If localhost fails, use your LAN IP:
# swarm init -- --advertise-addr $(hostname -I | awk '{print $1}')
```

## 3) Deploy the stack

```bash
sugar swarm:stack deploy --stack mystack
```

## 4) Verify it’s up

```bash
# list stacks & tasks
sugar swarm:stack ls
sugar swarm:stack ps --stack mystack

# inspect the web service
sugar swarm:service inspect --services web --stack mystack
```

## 5) Test it

```bash
curl -s http://127.0.0.1:8080 | grep -i hostname
# run a few times; Swarm VIP LB should alternate containers
```

## 6) Logs, scale, update

```bash
# logs
sugar swarm:service logs --services web --stack mystack --tail 50

# scale on the fly
sugar swarm:service scale --stack mystack --replicas web=3

# or edit replicas in YAML and re-deploy (rolling update)
sugar swarm:stack deploy --stack mystack
```

## 7) Rollback (per-service)

```bash
sugar swarm:service rollback --service web
```

## 8) Tear down

```bash
# remove the stack (if your Sugar has stack rm; otherwise use docker)
sugar swarm:stack rm --stack mystack || docker stack rm mystack

# leave swarm
sugar swarm leave -- --force
```

---

## Notes & gotchas (same as native Swarm, but Sugar-friendly)

- **`deploy:` block is required** for replicas; it’s only honored by Swarm (i.e., via `swarm:stack deploy`), not by plain `docker compose up`.
- **Overlay network**: let Swarm create it from the file (no `external:`), unless you explicitly want to pre-create a named overlay:
  `docker network create --driver overlay webnet`
- **Pass-through options**: the `--` separator you use is correct, e.g. `swarm init -- --advertise-addr ...`.
- If you reuse your test stack (`test-stack`) that exposes `18000..18002`, your `smoke-swarm-service-inspect` curl loop already validates reachability.
