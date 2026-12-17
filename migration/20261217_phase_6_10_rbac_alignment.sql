-- Phase 6.10: Align profiles and archon_roles_permissions SSOT
-- 1. Align pobot@archon.ai role from 'agent' to 'ai_agent' to match archon_roles_permissions
UPDATE profiles
SET role = 'ai_agent'
WHERE email = 'pobot@archon.ai'
  AND role = 'agent';

-- 2. Ensure manager role includes 'stats:view:own' so Charlie's sidebar and StatsPage permissions match
UPDATE archon_roles_permissions
SET permissions = (
    SELECT ARRAY(
        SELECT DISTINCT elem
        FROM unnest(COALESCE(permissions, ARRAY[]::text[]) || ARRAY['stats:view:own']) AS elem
        ORDER BY elem
    )
)
WHERE role = 'manager'
  AND NOT ('stats:view:own' = ANY(COALESCE(permissions, ARRAY[]::text[])));
