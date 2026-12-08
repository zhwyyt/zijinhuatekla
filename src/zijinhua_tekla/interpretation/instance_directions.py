"""Read the direction evidence produced by the single-instance geometry stage."""


def instance_directions(row):
    facts = row.get("localGeometry")
    if facts is not None:
        if facts["partId"] != row["id"] or facts["assembly"] != row["assembly"]:
            raise ValueError("局部几何事实与实例不符")
        # Empty physical regions are retained in L2 with their reason; they
        # cannot contribute any directional support to grouping or previews.
        empty = [r for r in facts["regions"] if not r["finalFaceIds"]]
        if empty:
            return dict(facts, regions=[r for r in facts["regions"] if r["finalFaceIds"]],
                        issues=[*facts.get("issues", []),
                                *[f"{r['regionId']}：{r['reason']}" for r in empty]])
        return facts
    return dict(partId=row["id"], partPosition=row["part"], assembly=row["assembly"],
                family=row["family"], origin=row["frame"]["origin"], regions=[], curves=[],
                reason="缺少单件局部几何事实，需重跑几何解释")
