import copy
import unittest

from zijinhua_tekla.geometry_facts.bracket_support import side_relations
from zijinhua_tekla.interpretation.support_brackets import group_supports


def specimen(plate=False):
    parts, rows, links = {}, {}, []
    def member(pid, axis=None, normal=None, points=(), profile=""):
        region = dict(candidates=[dict(source="型材延伸",axis=axis)] if axis else [])
        if normal:
            region.update(plateNormal=normal,broadFaceIds=["up","down"])
        parts[pid] = dict(native=dict(profile=profile),localGeometry=dict(regions=[region],
            materialVertices=points,facePlanes={"down":dict(normal=[0,0,-1])}))
        rows[pid] = dict(roots=[])
    def contact(p,q,pos,faces=("a","b")):
        hit = dict(contactState="COPLANAR",areaMm2=8,faces=list(faces),point=pos,boundary=[pos])
        if q=="host":
            rows[p]["roots"].append(dict(host=q,contacts=[hit]))
        else:
            links.append(dict(parts=[p,q],contacts=[hit]))
    member("host",points=[[0,0,0],[500,20,70]])
    member("edge",None if plate else [1,0,0], [0,0,1] if plate else None, [[0,15,60],[500,120,70]])
    for n,x in enumerate((50,450)):
        arm,brace=f"arm{n}",f"brace{n}"
        if plate:
            member(brace,normal=[1,0,0])
            contact(brace,"host",[x,20,25])
            contact("edge",brace,[x,90,60],["down","top"])
        else:
            member(arm,[0,1,0],points=[[x,20,60],[x,120,70]],profile="C100")
            member(brace,[0,.8,.6],profile="SHS50")
            contact(arm,"host",[x,20,65])
            contact(arm,brace,[x,90,60])
            contact(brace,"host",[x,20,10])
            contact(arm,"edge",[x,120,65])
    return parts,rows,links


class SupportBracketTests(unittest.TestCase):
    def groups(self,data,occupied=()):
        parts,rows,links=data
        relations=side_relations(parts,rows,links,[1,0,0])
        return group_supports("beam",relations,set(occupied))

    def test_geometry_handoff_has_no_roles(self):
        import json
        parts,rows,edges=specimen()
        relations=side_relations(parts,rows,edges,[1,0,0])
        payload=json.dumps(relations)
        for key in ("kind","carrier","support","arm","roles","supports"):
            self.assertNotIn('"'+key+'":',payload)
        self.assertEqual(len(group_supports("beam",json.loads(payload),set())),1)
        for record in relations:
            record["directions"].pop("brace1",None)
        self.assertEqual(group_supports("beam",relations,set()),[])

    def test_channel_and_tube(self):
        groups=self.groups(specimen())
        self.assertEqual([len(g["supports"]) for g in groups],[2])
        self.assertEqual(set(groups[0]["roles"].values()),{"承托架横杆","承托架斜撑","承托架外沿件"})

    def test_plate_shelf_and_two_ribs(self):
        groups=self.groups(specimen(True))
        self.assertEqual(groups[0]["roles"],{"edge":"承托架托板","brace0":"承托架肋板","brace1":"承托架肋板"})

    def test_missing_return_or_contact(self):
        data=specimen()
        data[1]["brace1"]["roots"]=[]
        self.assertEqual(self.groups(data),[])
        data=specimen(True)
        data[2][0]["contacts"][0]["contactState"]="CLEARANCE"
        self.assertEqual(self.groups(data),[])

    def test_competing_role_or_missing_upper_face(self):
        self.assertEqual(self.groups(specimen(),["arm0"]),[])
        data=specimen(True)
        data[0]["edge"]["localGeometry"]["facePlanes"]={}
        self.assertEqual(self.groups(data),[])

    def test_duplicate_contacts_do_not_add_supports(self):
        data=specimen()
        data[2].extend(copy.deepcopy(data[2]))
        self.assertEqual(len(self.groups(data)[0]["supports"]),2)
