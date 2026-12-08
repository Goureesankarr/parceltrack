# Deployment (AWS EC2)

ParcelTrack runs on one small EC2 instance in **ap-south-1 (Mumbai)**, with the app and PostgreSQL as two Docker containers.

```
 internet ──► port 80 ──► [ app: FastAPI ] ──private Docker network──► [ db: PostgreSQL 16 ]
                              EC2 t4g.micro (ARM, Amazon Linux 2023), Elastic IP
```

| Piece | Choice | Why |
|---|---|---|
| Compute | `t4g.micro` (2 vCPU ARM, 1 GB RAM) + 1 GB swap | Cheapest always-on option; ARM (Graviton) is ~20% cheaper than x86 |
| OS | Amazon Linux 2023 | Maintained by AWS, Docker in its package repo |
| Database | PostgreSQL 16 in a container, data on a Docker volume | No managed-DB cost for a demo; not published to the internet |
| Network | Security group allows **only TCP 80**; no SSH port open | Smallest attack surface |
| Access | Instance role with `AmazonSSMManagedInstanceCore` | Admin through AWS Systems Manager instead of SSH keys |
| Address | Elastic IP | The URL survives instance stop/start |
| Disk | 10 GB gp3, encrypted | |
| Metadata | IMDSv2 required | Blocks a common credential-theft path |
| Secrets | DB password generated on the server into `/etc/parceltrack.env` (root-only) | Never in git |

## How it was set up

The instance was launched with [`ec2-user-data.sh`](ec2-user-data.sh) as **user data**, so the first boot does everything:
installs Docker and git, clones this repo, and runs [`deploy.sh setup`](deploy.sh), which starts PostgreSQL, builds the image, loads the database (`python -m etl.setup_db`) and starts the app.

## Shipping a code change

Push to GitHub, then on the instance (through **Systems Manager → Session Manager**, or `aws ssm send-command`):

```bash
sudo bash /opt/parceltrack/deploy/deploy.sh update
```

This pulls, rebuilds and restarts only the app container. The database and its data are untouched.

## Costs and turning it off

Roughly **$8.65/month** (on-demand, Mumbai): instance $0.0056/h ≈ $4.10, public IPv4 $0.005/h ≈ $3.65, 10 GB gp3 ≈ $0.91.

- **Stop the instance** (EC2 console → Instances → Stop) to pause compute charges. The Elastic IP and disk are still billed (≈ $4.55/month). Start it again any time: same address, data intact.
- **Remove everything:** terminate the instance, then release the Elastic IP, then delete the `parceltrack-web` security group and the `parceltrack-ec2` IAM role and instance profile. All resources are tagged `Project=parceltrack`.

## What production would add

- HTTPS: a domain name plus a load balancer with an ACM certificate (or Caddy/nginx with Let's Encrypt).
- Amazon RDS for PostgreSQL: automated backups, patching and failover.
- CI/CD: GitHub Actions running the tests, building the image, pushing it to ECR, and deploying.
- CloudWatch alarms on the health check and instance CPU.
