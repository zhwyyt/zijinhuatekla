using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Web.Script.Serialization;
using Tekla.Structures;
using Tekla.Structures.Geometry3d;
using Tekla.Structures.Model;
using Tekla.Structures.Solid;

// Read-only public SDK probe. Does not change model, selection, or work plane.
internal static class CurvedGeometryProbe
{
    static Dictionary<string, object> Obj(params object[] items) {
        var r = new Dictionary<string, object>();
        for (int i=0;i<items.Length;i+=2) r.Add((string)items[i],items[i+1]);
        return r;
    }
    static object PointValue(Point p) { return new double[]{p.X,p.Y,p.Z}; }
    static object CaptureSolid(Part part, Solid.SolidCreationTypeEnum mode, Matrix global) {
        try {
            var solid = part.GetSolid(mode);
            var faces = new List<object>(); var edges = new List<object>();
            var fe = solid.GetFaceEnumerator();
            while(fe.MoveNext()) {
                var f=(Face)fe.Current; var loops=new List<object>(); var le=f.GetLoopEnumerator();
                while(le.MoveNext()) {
                    var vertices=new List<object>(); var ve=((Loop)le.Current).GetVertexEnumerator();
                    while(ve.MoveNext()) vertices.Add(PointValue(global.Transform((Point)ve.Current)));
                    loops.Add(vertices);
                }
                Point o=global.Transform(new Point());
                Point n=global.Transform(new Point(f.Normal.X,f.Normal.Y,f.Normal.Z));
                faces.Add(Obj("normal",new double[]{n.X-o.X,n.Y-o.Y,n.Z-o.Z},"originPartId",f.OriginPartId.ID,"loops",loops));
            }
            var ee=solid.GetEdgeEnumerator();
            while(ee.MoveNext()) {
                var e=(Edge)ee.Current;
                edges.Add(Obj("type",e.Type.ToString(),"start",PointValue(global.Transform(e.StartPoint)),"end",PointValue(global.Transform(e.EndPoint))));
            }
            return Obj("status","READ","mode",mode.ToString(),"faces",faces,"edges",edges);
        } catch(Exception e) {return Obj("status","ERROR","mode",mode.ToString(),"error",e.GetType().Name+": "+e.Message);}
    }
    static object Members(Type t) {
        return t.GetMembers(BindingFlags.Public|BindingFlags.Instance|BindingFlags.DeclaredOnly)
            .Select(m=>m.ToString()).OrderBy(s=>s).ToArray();
    }
    static int Main(string[] args) {
        try {
            if(args.Length!=3) throw new ArgumentException("output, sdk path, and id:guid comma list required");
            if(File.Exists(args[0])) throw new IOException("output exists");
            AppDomain.CurrentDomain.AssemblyResolve+=(s,e)=> {
                string p=Path.Combine(args[1],new AssemblyName(e.Name).Name+".dll");
                return File.Exists(p)?System.Reflection.Assembly.LoadFrom(p):null;
            };
            if(String.IsNullOrEmpty(Environment.GetEnvironmentVariable("SESSIONNAME"))) Environment.SetEnvironmentVariable("SESSIONNAME","Console");
            return Read(args);
        } catch(Exception e) {Console.Error.WriteLine(e.ToString());return 2;}
    }
    static int Read(string[] args) {
        var model=new Model();
        var result=Obj("schema","curvedGeometryProbe.v1","connection",model.GetConnectionStatus(),
            "edgePublicMembers",Members(typeof(Edge)),"facePublicMembers",Members(typeof(Face)),
            "capturedUtc",DateTime.UtcNow.ToString("o"));
        var parts=new List<object>(); result["parts"]=parts;
        if(model.GetConnectionStatus()) {
            var info=model.GetInfo(); result["model"]=Obj("name",info.ModelName,"path",info.ModelPath);
            var plane=model.GetWorkPlaneHandler().GetCurrentTransformationPlane();
            var global=plane.TransformationMatrixToGlobal;
            foreach(string token in args[2].Split(',')) {
                var fields=token.Split(':'); int id=Int32.Parse(fields[0]);
                var identifier=new Identifier(id); string guid=model.GetGUIDByIdentifier(identifier);
                var row=Obj("partId",id,"guid",guid,"expectedGuid",fields[1]); parts.Add(row);
                if(!String.Equals(guid,fields[1],StringComparison.OrdinalIgnoreCase)) {row["state"]="GUID_MISMATCH_NOT_READ";continue;}
                var part=model.SelectModelObject(identifier) as Part;
                if(part==null) {row["state"]="PART_UNAVAILABLE";continue;}
                row["runtimeType"]=part.GetType().FullName;
                var centerLine=new List<object>();
                foreach(Point point in part.GetCenterLine(false)) centerLine.Add(PointValue(global.Transform(point)));
                row["centerLineWithoutCuts"]=centerLine;
                row["normal"]=CaptureSolid(part,Solid.SolidCreationTypeEnum.NORMAL,global);
                row["highAccuracy"]=CaptureSolid(part,Solid.SolidCreationTypeEnum.HIGH_ACCURACY,global);
                row["guidAfter"]=model.GetGUIDByIdentifier(identifier);
                row["state"]="READ_NOT_ATOMIC";
            }
        }
        var json=new JavaScriptSerializer(){MaxJsonLength=Int32.MaxValue};
        File.WriteAllText(args[0],json.Serialize(result),new System.Text.UTF8Encoding(false));
        Console.WriteLine("connection="+model.GetConnectionStatus()+" parts="+parts.Count);
        return model.GetConnectionStatus()?0:1;
    }
}
