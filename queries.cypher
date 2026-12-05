// Run individually in Neo4j Browser after starting GraphOps in Neo4j mode.
// 1. Visualize dependency topology
MATCH (a:GraphOpsAsset)-[r:DEPENDS_ON]->(b:GraphOpsAsset) RETURN a,r,b;

// 2. Abnormal dependencies for the web storefront
MATCH p=(a:GraphOpsAsset {id:'web'})-[:DEPENDS_ON*0..12]->(b:GraphOpsAsset)
WHERE b.status IN ['failed','degraded']
AND all(n IN nodes(p) WHERE single(m IN nodes(p) WHERE m=n))
RETURN b.name AS candidate,b.status AS observed, [n IN nodes(p) | n.name] AS evidence, length(p) AS hops ORDER BY hops;

// 3. Potential blast radius of database
MATCH (a:GraphOpsAsset)-[:DEPENDS_ON*1..12]->(b:GraphOpsAsset {id:'db'})
RETURN DISTINCT a.name AS affectedAsset ORDER BY affectedAsset;

// 4. Incident history
MATCH (e:GraphOpsEvent)-[:AFFECTS]->(a:GraphOpsAsset)
RETURN e.at AS time,a.name AS asset,e.previous AS previous,e.status AS observed,e.reason AS reason ORDER BY time DESC;

// 5. Count observed status only (UI additionally derives impacted status)
MATCH (a:GraphOpsAsset) RETURN a.status AS observed,count(a) AS assets;
