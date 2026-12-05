<?php

/**
 * Projects4Me Copyright (c) 2026. Licensing : http://legal.projects4.me/LICENSE.txt. Do not remove this line
 */

/**
 * The log of AI requests on a doc (Docs AI, Docassist D-008). Created by the person asking (docassistBehavior copies
 * the project and the acting agent); only the acting agent's user updates status, reason, usage and dateFinished.
 * No auditBehavior (the row is itself the log) and no delete route. Reads are authorized by doc.get and creates by
 * doccontent.update (permission map, D-075); update keeps docassist.update.
 */
$models['Docassist'] = array(
    'tableName' => 'docassists',
    'fts' => false,
    'fields' => array(
        'id' => array(
            'name' => 'id',
            'label' => 'LBL_DOCASSIST_ID',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'identifier' => true
        ),
        'docId' => array(
            'name' => 'docId',
            'label' => 'LBL_DOCASSIST_DOC',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'projectId' => array(
            'name' => 'projectId',
            'label' => 'LBL_DOCASSIST_PROJECT',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
        ),
        'kind' => array(
            'name' => 'kind',
            'label' => 'LBL_DOCASSIST_KIND',
            'type' => 'varchar',
            'length' => '10',
            'null' => false,
        ),
        'prompt' => array(
            'name' => 'prompt',
            'label' => 'LBL_DOCASSIST_PROMPT',
            'type' => 'text',
            'null' => true,
        ),
        'blockIds' => array(
            'name' => 'blockIds',
            'label' => 'LBL_DOCASSIST_BLOCK_IDS',
            'type' => 'text',
            'null' => true,
        ),
        'requestedBy' => array(
            'name' => 'requestedBy',
            'label' => 'LBL_DOCASSIST_REQUESTED_BY',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'agentId' => array(
            'name' => 'agentId',
            'label' => 'LBL_DOCASSIST_AGENT',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
        ),
        'agentUserId' => array(
            'name' => 'agentUserId',
            'label' => 'LBL_DOCASSIST_AGENT_USER',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'status' => array(
            'name' => 'status',
            'label' => 'LBL_DOCASSIST_STATUS',
            'type' => 'varchar',
            'length' => '10',
            'null' => false,
        ),
        'reason' => array(
            'name' => 'reason',
            'label' => 'LBL_DOCASSIST_REASON',
            'type' => 'varchar',
            'length' => '50',
            'null' => true,
        ),
        'inputTokens' => array(
            'name' => 'inputTokens',
            'label' => 'LBL_DOCASSIST_INPUT_TOKENS',
            'type' => 'int',
            'null' => true,
        ),
        'outputTokens' => array(
            'name' => 'outputTokens',
            'label' => 'LBL_DOCASSIST_OUTPUT_TOKENS',
            'type' => 'int',
            'null' => true,
        ),
        'costUsd' => array(
            'name' => 'costUsd',
            'label' => 'LBL_DOCASSIST_COST_USD',
            'type' => 'float',
            'length' => '11',
            'null' => true,
        ),
        'createdUser' => array(
            'name' => 'createdUser',
            'label' => 'LBL_DOCASSIST_CREATED_USER',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'createdUserName' => array(
            'name' => 'createdUserName',
            'label' => 'LBL_DOCASSIST_CREATED_USER_NAME',
            'type' => 'varchar',
            'length' => '50',
            'null' => false,
            'linkedTo' => 'createdUser'
        ),
        'dateCreated' => array(
            'name' => 'dateCreated',
            'label' => 'LBL_DOCASSIST_DATE_CREATED',
            'type' => 'datetime',
            'null' => true,
        ),
        'dateFinished' => array(
            'name' => 'dateFinished',
            'label' => 'LBL_DOCASSIST_DATE_FINISHED',
            'type' => 'datetime',
            'null' => true,
        ),
        'deleted' => array(
            'name' => 'deleted',
            'label' => 'LBL_DOCASSIST_DELETED',
            'type' => 'bool',
            'length' => '1',
            'null' => false,
            'default' => 0,
            'acl' => false
        ),
    ),
    'indexes' => array(
        'id' => 'primary',
        'projectIdDateCreated' => ['type' => 'index', 'columns' => ['projectId', 'dateCreated']],
        'requestedByDateCreated' => ['type' => 'index', 'columns' => ['requestedBy', 'dateCreated']],
        'docId' => 'INDEX',
    ),
    'foriegnKeys' => array(

    ),
    'triggers' => array(

    ),
    'functions' => array(),
    'relationships' => array(
        'hasOne' => array(
            'doc' => array(
                'primaryKey' => 'docId',
                'relatedModel' => '\Gaia\MVC\Models\Doc',
                'relatedKey' => 'id'
            ),
            'project' => array(
                'primaryKey' => 'projectId',
                'relatedModel' => '\Gaia\MVC\Models\Project',
                'relatedKey' => 'id'
            ),
            'agent' => array(
                'primaryKey' => 'agentId',
                'relatedModel' => '\Gaia\MVC\Models\Agent',
                'relatedKey' => 'id'
            ),
            'requester' => array(
                'primaryKey' => 'requestedBy',
                'relatedModel' => '\Gaia\MVC\Models\User',
                'relatedKey' => 'id'
            ),
            'agentUser' => array(
                'primaryKey' => 'agentUserId',
                'relatedModel' => '\Gaia\MVC\Models\User',
                'relatedKey' => 'id'
            ),
            'createdBy' => array(
                'primaryKey' => 'createdUser',
                'relatedModel' => '\Gaia\MVC\Models\User',
                'relatedKey' => 'id'
            ),
        ),
    ),
    'behaviors' => array(
        'docassistBehavior',
        'dateCreatedBehavior',
        'createdUserBehavior',
    ),
    'acl' => [
        'groups' => ['Project'],
        'groupKeys' => [
            'Project' => 'projectId',
        ],
        'permissions' => [
            'get' => 'doc.get',
            'create' => 'doccontent.update',
        ],
    ],
);

return $models;
