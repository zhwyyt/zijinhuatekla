import unittest
import numpy as np

from zijinhua_tekla.classifiers.spatial_axis_candidates import group_support, opposing_boundaries


def member(pid, span, source="路径"):
    return dict(parentPartId=pid, regionId=pid, candidateId=pid, position=pid,
                source=source,direction=[0,0,1],interval=span)


def check(members, normals, links):
    regions={m["regionId"]:dict(finalFaceIds=["F"],plateNormal=n,center=[0,0,0]) for m,n in zip(members,normals)}
    g=dict(groupId="g",direction=[0,0,1],members=members)
    return group_support(g,np.zeros(3),{},regions,links)["components"]


def link(p,q,z):
    return dict(id=p+q,parts=[p,q],kind="weld",witnesses=[
        dict(points=[[0,0,z],[0,0,z+1]],faces=["F","F"])])


class SpatialAxisCases(unittest.TestCase):
    def test_short_box_height_supported_by_perpendicular_joined_walls(self):
        ids=["a","b","c","d"]
        parts=[member(i,[0,600],"面内横向") for i in ids]
        normals=[[1,0,0],[0,1,0]]*2
        c=check(parts,normals,[link(i,j,50) for i,j in zip(ids,ids[1:]+ids[:1])])
        self.assertEqual(len(c),1)
        self.assertEqual(c[0]["prioritySupportMm"],600)
        self.assertEqual(c[0]["partIds"],ids)

    def test_remote_witness_and_unlocated_relation_do_not_join_material(self):
        parts=[member("a",[0,100]),member("b",[0,100])]
        unlocated=dict(id=2,parts=["a","b"],kind="weld",witnesses=[])
        components=check(parts,[[1,0,0],[0,1,0]],[link("a","b",200),unlocated])
        self.assertEqual(len(components),2)
        self.assertTrue(all(c["prioritySupportMm"]==0 for c in components))

    def test_tapered_face_has_finite_run_and_depth_change(self):
        ring=[[0,0,100],[1000,0,100],[1000,0,-40],[800,0,-40],[700,0,0],[0,0,0]]
        face=dict(id="F",loops=[dict(vertices=ring)],normal=[0,1,0])
        edge=dict(face="F",edgeIndex=3,ends=ring[3:5])
        evidence=opposing_boundaries(dict(finalFaces=[face]),edge,[1,0,0])
        self.assertEqual(evidence[0]["runMm"],100)
        self.assertEqual(evidence[0]["depthAtEndsMm"],[100,140])
