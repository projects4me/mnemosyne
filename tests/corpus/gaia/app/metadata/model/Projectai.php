<?php

/**
 * Projects4Me Copyright (c) 2026. Licensing : http://legal.projects4.me/LICENSE.txt. Do not remove this line
 */

/**
 * The AI switch and limits of one project (Docs AI, Docassist D-008): one row per project, so the unique index on
 * projectId refuses a second. The acting agent must be live, delegable and in the project's workspace
 * (projectaiBehavior). There is no delete: a project switches AI off with enabled = false.
 * Reads are projectai.get and projectai.list, writes projectai.create and projectai.update.
 */
$models['Projectai'] = array(
    'tableName' => 'projectais',
    'fts' => false,
    'fields' => array(
        'id' => array(
            'name' => 'id',
            'label' => 'LBL_PROJECTAI_ID',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'identifier' => true
        ),
        'projectId' => array(
            'name' => 'projectId',
            'label' => 'LBL_PROJECTAI_PROJECT',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
        ),
        'enabled' => array(
            'name' => 'enabled',
            'label' => 'LBL_PROJECTAI_ENABLED',
            'type' => 'bool',
            'length' => '1',
            'default' => 0,
            'null' => false,
        ),
        'provider' => array(
            'name' => 'provider',
            'label' => 'LBL_PROJECTAI_PROVIDER',
            'type' => 'varchar',
            'length' => '50',
            'null' => true,
        ),
        'agentId' => array(
            'name' => 'agentId',
            'label' => 'LBL_PROJECTAI_AGENT',
            'type' => 'varchar',
            'length' => '36',
            'null' => true,
        ),
        'userRequestsPerHour' => array(
            'name' => 'userRequestsPerHour',
            'label' => 'LBL_PROJECTAI_USER_REQUESTS_PER_HOUR',
            'type' => 'int',
            'null' => true,
        ),
        'projectRequestsPerHour' => array(
            'name' => 'projectRequestsPerHour',
            'label' => 'LBL_PROJECTAI_PROJECT_REQUESTS_PER_HOUR',
            'type' => 'int',
            'null' => true,
        ),
        'userBudgetUsd' => array(
            'name' => 'userBudgetUsd',
            'label' => 'LBL_PROJECTAI_USER_BUDGET_USD',
            'type' => 'float',
            'length' => '11',
            'null' => true,
        ),
        'projectBudgetUsd' => array(
            'name' => 'projectBudgetUsd',
            'label' => 'LBL_PROJECTAI_PROJECT_BUDGET_USD',
            'type' => 'float',
            'length' => '11',
            'null' => true,
        ),
        'createdUser' => array(
            'name' => 'createdUser',
            'label' => 'LBL_PROJECTAI_CREATED_USER',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'createdUserName' => array(
            'name' => 'createdUserName',
            'label' => 'LBL_PROJECTAI_CREATED_USER_NAME',
            'type' => 'varchar',
            'length' => '50',
            'null' => false,
            'linkedTo' => 'createdUser'
        ),
        'modifiedUser' => array(
            'name' => 'modifiedUser',
            'label' => 'LBL_PROJECTAI_MODIFIED_USER',
            'type' => 'varchar',
            'length' => '36',
            'null' => false,
            'relatedIdentifier' => true
        ),
        'modifiedUserName' => array(
            'name' => 'modifiedUserName',
            'label' => 'LBL_PROJECTAI_MODIFIED_USER_NAME',
            'type' => 'varchar',
            'length' => '50',
            'null' => false,
            'linkedTo' => 'modifiedUser'
        ),
        'dateCreated' => array(
            'name' => 'dateCreated',
            'label' => 'LBL_PROJECTAI_DATE_CREATED',
            'type' => 'datetime',
            'null' => true,
        ),
        'dateModified' => array(
            'name' => 'dateModified',
            'label' => 'LBL_PROJECTAI_DATE_MODIFIED',
            'type' => 'datetime',
            'null' => true,
        ),
        'deleted' => array(
            'name' => 'deleted',
            'label' => 'LBL_PROJECTAI_DELETED',
            'type' => 'bool',
            'length' => '1',
            'null' => false,
            'default' => 0,
            'acl' => false
        ),
    ),
    'indexes' => array(
        'id' => 'primary',
        'projectId' => 'unique',
        'agentId' => 'INDEX',
    ),
    'foriegnKeys' => array(

    ),
    'triggers' => array(

    ),
    'functions' => array(),
    'relationships' => array(
        'hasOne' => array(
            'project' => array(
                'primaryKey' => 'projectId',
                'relatedModel' => '\\Gaia\\MVC\\Models\\Project',
                'relatedKey' => 'id'
            ),
            'agent' => array(
                'primaryKey' => 'agentId',
                'relatedModel' => '\\Gaia\\MVC\\Models\\Agent',
                'relatedKey' => 'id'
            ),
            'createdBy' => array(
                'primaryKey' => 'createdUser',
                'relatedModel' => '\Gaia\MVC\Models\User',
                'relatedKey' => 'id'
            ),
            'modifiedBy' => array(
                'primaryKey' => 'modifiedUser',
                'relatedModel' => '\Gaia\MVC\Models\User',
                'relatedKey' => 'id'
            ),
        ),
    ),
    'behaviors' => array(
        'projectaiBehavior',
        'auditBehavior',
        'dateCreatedBehavior',
        'dateModifiedBehavior',
        'createdUserBehavior',
        'modifiedUserBehavior',
        'softDeleteBehavior',
    ),
    'acl' => [
        'groups' => ['Project'],
        'groupKeys' => [
            'Project' => 'projectId',
        ],
    ],
);

return $models;
