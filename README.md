# CloudForge

Plan a two-zone Amazon VPC in Terraform and inspect the address layout offline. The default region is Mumbai (ap-south-1). The provider chooses the first two available standard zones in the selected account.

## Preview without credentials

Run `python3 preview.py` with Python 3.10+ and `python3 -m unittest -v` to check the allocation rules. Try `python3 preview.py 10.8.0.0/16` for an alternate range.

| Zone | Public subnet | Private subnet |
|---|---|---|
| 1 | 10.42.0.0/24 | 10.42.2.0/24 |
| 2 | 10.42.1.0/24 | 10.42.3.0/24 |

Only the public pair has a default route to the internet gateway. Public IP auto-assignment stays disabled. The private pair inherits the new VPC's local-only main route table. No NAT gateway, instances or load balancer are provisioned.

## Validate and review

Use Terraform 1.5+ and internet access for provider installation.

```sh
terraform init
terraform validate
```

In a dedicated AWS sandbox with credentials configured externally, run `terraform plan -var='network=10.8.0.0/16'`. Compare the four ranges to the Python preview. The preview models subnet arithmetic only. Check existing network ranges before connecting another VPC.

CI validates without applying. Applying creates real AWS resources and may incur charges. Keep state private. If you deploy the example, review a destroy plan with the same variables before cleanup.
