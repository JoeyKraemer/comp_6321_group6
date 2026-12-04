-- 6. How the papers are spread over shards and replicas
SELECT getMacro('shard') AS shard,
       getMacro('replica') AS replica,
       count() AS papers,
       countIf(length(embedding) = 384) AS with_embedding
FROM clusterAllReplicas('comp6321_cluster', arxiv.papers_local)
GROUP BY shard, replica
ORDER BY shard, replica;
