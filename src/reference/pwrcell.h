////////////////////////////////////////////////////////////
//     pwrcell.h                                          //
//                                                        //
//     Supermicro Computer Confidential                   //
//                                                        //
//     Copyright (c) 2026 by Supermicro Computer          //
//     All rights reserved                                //
//                                                        //
////////////////////////////////////////////////////////////
#ifndef PWRCELL_H
#define PWRCELL_H

////////////////////////////////////////////////////////////
// Include File                                           //
////////////////////////////////////////////////////////////
#include "_user.h"

////////////////////////////////////////////////////////////
// Definitions                                            //
////////////////////////////////////////////////////////////
typedef struct
{
    UINT8 condition;
    UINT8 permit;
    UINT8 cnt;
    UINT8 cycle;
}pwrcell_HL_t;

typedef struct
{
    UINT8 condition;
    UINT8 polar;
}pwrcell_F_t;

typedef struct
{
    pwrcell_HL_t hi;
    pwrcell_HL_t lo;
    pwrcell_F_t force;
}pwrcell_t;

////////////////////////////////////////////////////////////
// Function Declaration                                   //
////////////////////////////////////////////////////////////
void pwrcell_Init(pwrcell_t* info, const UINT8 cycle_hi, const UINT8 cycle_lo, const UINT8 polar);
void pwrcell_handle(pwrcell_t* info, const UINT8 t_hi, const UINT8 t_lo, volatile uint32_t* pin);

#endif  //PWRCELL_H
