import unittest
from review import review
from preview import layout

NETWORK = "10.1.0.0/16"


def fixture():
    def resource(address, **values):
        return {"address": address, "mode": "managed", "values": values}
    items = [resource("aws_vpc.lab", cidr_block=NETWORK)]
    for name, _, block in layout(NETWORK):
        items.append(resource(f'aws_subnet.lab["{name}"]', cidr_block=block, map_public_ip_on_launch=False))
    items += [resource("aws_internet_gateway.edge"),
              resource("aws_route_table.public", route=[{"cidr_block":"0.0.0.0/0"}]),
              *[resource(f'aws_route_table_association.public["public-{i}"]') for i in (1,2)]]
    return {"format_version":"1.2","planned_values":{"root_module":{"resources":items}},
            "resource_changes":[{"address":r["address"],"mode":"managed","change":{"actions":["create"]}} for r in items]}


class PlanReview(unittest.TestCase):
    def test_expected_layout(self):
        self.assertEqual(review(fixture(), NETWORK), [])

    def test_drift_and_replacement(self):
        p = fixture(); items = p["planned_values"]["root_module"]["resources"]
        items.pop()
        items[1]["values"]["map_public_ip_on_launch"] = True
        p["resource_changes"][0]["change"]["actions"]=["delete","create"]
        self.assertEqual(len(review(p, NETWORK)), 3)

    def test_incomplete_or_malformed(self):
        for p in ({}, [], {"format_version":"1.2","planned_values":None}):
            self.assertTrue(review(p, NETWORK))
        p=fixture(); p["complete"]=False
        self.assertTrue(review(p, NETWORK))
        p=fixture(); del p["resource_changes"]
        self.assertTrue(review(p, NETWORK))

    def test_unknown_and_nested(self):
        p=fixture(); root=p["planned_values"]["root_module"]
        root["resources"][1]["values"].pop("map_public_ip_on_launch")
        root["child_modules"]=[{"address":"module.unreviewed"}]
        self.assertGreaterEqual(len(review(p, NETWORK)),2)
        p=fixture(); p["resource_changes"][1]["change"]["after_unknown"]={"cidr_block":True}
        self.assertTrue(review(p, NETWORK))

    def test_unexpected_route_and_duplicates(self):
        p=fixture(); root=p["planned_values"]["root_module"]["resources"]
        next(r for r in root if r["address"]=="aws_route_table.public")["values"]["route"][0]["nat_gateway_id"]="nat-foo"
        root.append(root[0])
        root.append({"address":"aws_route_table.private","mode":"managed","values":{}})
        self.assertGreaterEqual(len(review(p, NETWORK)),3)
