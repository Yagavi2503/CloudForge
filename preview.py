"""Preview the network locally without AWS credentials."""
import ipaddress
import argparse


def layout(cidr):
    network = ipaddress.IPv4Network(cidr)
    if network.prefixlen != 16 or not network.subnet_of(ipaddress.IPv4Network("10.0.0.0/8")):
        raise ValueError("Expected 10.x.0.0/16")
    blocks = network.subnets(new_prefix=24)
    for index in range(4):
        zone = index % 2 + 1
        tier = 'public' if index < 2 else 'private'
        yield f'{tier}-{zone}', zone, str(next(blocks))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('network', nargs='?', default='10.42.0.0/16')
    args = parser.parse_args()
    try:
        for name, zone, cidr in layout(args.network):
            print(f'{name:12} zone {zone}    {cidr}')
    except ValueError as exc:
        parser.error(str(exc))
