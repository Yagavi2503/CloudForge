terraform {
  required_version = ">= 1.5.0"
  required_providers {
    aws = {
      source  = "hashicorp/aws"
      version = "~> 5.0"
    }
  }
}

variable "region" {
  type    = string
  default = "ap-south-1"
}

variable "network" {
  type    = string
  default = "10.42.0.0/16"
  validation {
    condition     = can(regex("^10\\\\.[0-9]{1,3}\\\\.0\\\\.0/16$", var.network)) && can(cidrnetmask(var.network))
    error_message = "Supply an aligned 10.x.0.0/16 network."
  }
}

provider "aws" {
  region = var.region
}

data "aws_availability_zones" "available" {
  state = "available"
  filter {
    name   = "zone-type"
    values = ["availability-zone"]
  }
}

locals {
  subnets = { for i in range(4) : format("%s-%d", i < 2 ? "public" : "private", i % 2 + 1) => i }
}

resource "aws_vpc" "lab" {
  cidr_block           = var.network
  enable_dns_hostnames = true
  tags                 = { Name = "cloudforge" }
}

resource "aws_subnet" "lab" {
  for_each          = local.subnets
  vpc_id            = aws_vpc.lab.id
  availability_zone = data.aws_availability_zones.available.names[each.value % 2]
  cidr_block        = cidrsubnet(var.network, 8, each.value)
  tags              = { Name = "cloudforge-${each.key}" }
}

resource "aws_internet_gateway" "edge" {
  vpc_id = aws_vpc.lab.id
}

resource "aws_route_table" "public" {
  vpc_id = aws_vpc.lab.id
  route {
    cidr_block = "0.0.0.0/0"
    gateway_id = aws_internet_gateway.edge.id
  }
}

resource "aws_route_table_association" "public" {
  for_each       = { for k, i in local.subnets : k => i if i < 2 }
  subnet_id      = aws_subnet.lab[each.key].id
  route_table_id = aws_route_table.public.id
}

output "layout" {
  value = { for name, subnet in aws_subnet.lab : name => {
    zone = subnet.availability_zone
    cidr = subnet.cidr_block
  } }
}
