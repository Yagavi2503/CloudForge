import unittest
from review import review
from preview import layout


class PlanReview(unittest.TestCase):
    def test_drift_and_replacement(self):
        network = "10.1.0.0/16"
        items = [{"address": "aws_vpc.lab", "values": {"cidr_block": network}}]
        for name, _, block in layout(network):
            items.append({"address": f'aws_subnet.lab["{name}"]', "values": {"cidr_block": block}})
        plan = {"planned_values": {"root_module": {"resources": items}}}
        self.assertEqual(review(plan, network), [])
        items.pop()
        items[1]["values"]["map_public_ip_on_launch"] = True
        plan["resource_changes"] = [{"address": "aws_vpc.lab", "change": {"actions": ["delete", "create"]}}]
        self.assertEqual(len(review(plan, network)), 3)

    def test_empty_plan_fails(self):
        self.assertEqual(len(review({}, "10.1.0.0/16")), 5)
